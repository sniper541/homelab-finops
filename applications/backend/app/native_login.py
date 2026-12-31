"""Browser session endpoints for the opt-in FinOps native login pilot."""
from datetime import timedelta
from functools import lru_cache
from hashlib import sha256
import os
from secrets import token_urlsafe
from time import time
from uuid import uuid4

from cryptography.fernet import InvalidToken, MultiFernet
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field

from app.auth import bot_telegram_id
from app.database import get_connection
from app.link import PrivateRoute
from app.native_enrollment import NO_STORE
from app.native_mfa import Confirmation, matching_counter, totp_keys
from app.native_sessions import (
    SESSION_COOKIE, issue_session, login_enabled_for_browser, native_owner_role, owner_mfa_only_enabled,
    password_only_enabled, require_web_origin, revoke_session, session_user_id, telegram_login_enabled,
)
from app.native_telegram import begin_telegram_login, telegram_account, telegram_return
from app.passwords import PASSWORD_SLOT, hash_password, verify_password
from app.registration import admit_telegram_profile

_LIFETIME = timedelta(hours=8)
_MFA_LIFETIME = timedelta(days=7)
_OTP_COOKIE = "__Host-finops-otp"
_REMEMBER_COOKIE = "__Host-finops-remember"
_REMEMBER_TTL = int(_MFA_LIFETIME.total_seconds())
_OTP_TTL = 180
_RECOVERY_TTL = 600
_COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "strict"}


def login_enabled():
    if not login_enabled_for_browser():
        raise HTTPException(404, "Not found", headers=NO_STORE)


router = APIRouter(prefix="/auth/native", dependencies=[Depends(login_enabled)], route_class=PrivateRoute)


def recovery_enabled() -> bool:
    return os.getenv("FINOPS_TELEGRAM_RECOVERY") == "enabled"


def require_recovery():
    if not recovery_enabled():
        raise HTTPException(404, "Not found", headers=NO_STORE)


recovery_bot_router = APIRouter(
    prefix="/bot", dependencies=[Depends(login_enabled), Depends(require_recovery)], route_class=PrivateRoute,
)


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=512, pattern=r"^[A-Za-z0-9_=-]+$", repr=False)
    password: str = Field(min_length=15, max_length=1024, repr=False)


class PasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class LoginRequest(PasswordRequest):
    code: str | None = Field(default=None, pattern=r"^[0-9]{6}$", repr=False)


class BrowserConfirmation(Confirmation):
    remember: bool = True


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return hash_password(token_urlsafe(32))


def login_attempt(
    conn: Connection, *, user_id: int, last_counter: int | None = None,
):
    return conn.execute(
        """
        UPDATE public.native_auth_totp AS t
        SET login_attempts = CASE WHEN t.login_window_until <= statement_timestamp()
                                  THEN 1 ELSE t.login_attempts + 1 END,
            login_window_until = CASE WHEN t.login_window_until <= statement_timestamp()
                                     THEN statement_timestamp() + interval '5 minutes'
                                     ELSE t.login_window_until END
        FROM public.users AS u, public.native_auth_credentials AS c
        WHERE t.user_id = u.id AND t.user_id = c.user_id
          AND u.id = %s
          AND t.last_counter = COALESCE(%s, t.last_counter)
          AND u.is_active AND c.email_verified_at IS NOT NULL AND t.last_counter IS NOT NULL
          AND (t.login_window_until <= statement_timestamp() OR t.login_attempts < 5)
        RETURNING t.user_id, c.password_hash, t.encrypted_secret, t.last_counter,
                  floor(extract(epoch FROM statement_timestamp()) / 30)::bigint
        """,
        (user_id, last_counter),
    ).fetchone()


def password_attempt(conn: Connection, body: PasswordRequest):
    row = conn.execute(
        """
        UPDATE public.native_auth_credentials AS c
        SET password_attempts = CASE WHEN c.password_window_until <= statement_timestamp()
                                     THEN 1 ELSE c.password_attempts + 1 END,
            password_window_until = CASE WHEN c.password_window_until <= statement_timestamp()
                                          THEN statement_timestamp() + interval '5 minutes'
                                          ELSE c.password_window_until END
        FROM public.users AS u
        WHERE c.user_id = u.id AND c.email_normalized = %s
          AND u.is_active AND c.email_verified_at IS NOT NULL
          AND (c.password_window_until <= statement_timestamp() OR c.password_attempts < 5)
        RETURNING u.id, c.password_hash, u.keycloak_sub
        """,
        (body.email.lower(),),
    ).fetchone()
    if row is None:
        verify_password(body.password, _dummy_hash())
        return None
    if not verify_password(body.password, row[1]):
        return None
    conn.execute(
        "UPDATE public.native_auth_credentials SET password_attempts = 0 WHERE user_id = %s",
        (row[0],),
    )
    return row


def password_session(conn: Connection, user_id: int, matched: int, *, password_only: bool) -> str | None:
    lifetime = _LIFETIME if password_only else _MFA_LIFETIME
    token = issue_session(conn, user_id, lifetime, password_only=password_only)
    if token is None:
        return None
    conn.execute(
        "UPDATE public.native_auth_totp SET last_counter = %s, login_attempts = 0 WHERE user_id = %s",
        (matched, user_id),
    )
    record_login(conn, user_id)
    return token


def record_login(conn: Connection, user_id: int):
    conn.execute(
        """
        INSERT INTO public.audit_events (actor_id, action, request_id, result)
        VALUES (%s, 'auth.native.login', %s, 'allowed')
        """,
        (user_id, uuid4()),
    )


def browser_binding(user_id: int, password_hash: str, encrypted: bytes) -> str:
    version = sha256(password_hash.encode() + b":" + encrypted).hexdigest()
    return f"remember:{user_id}:{version}"


def browser_lifetime(keys: MultiFernet, cookie: str, binding: str) -> int:
    if not cookie or len(cookie) > 512:
        return 0
    try:
        version, expires = keys.decrypt(cookie, ttl=_REMEMBER_TTL).decode("ascii").rsplit(":", 1)
        remaining = int(expires) - int(time())
    except (InvalidToken, ValueError):
        return 0
    return remaining if version == binding and 0 < remaining <= _REMEMBER_TTL else 0


def login_response(token: str | None, lifetime: timedelta):
    if token is None:
        raise HTTPException(401, "Invalid sign-in", headers=NO_STORE)
    response = Response(status_code=204, headers=NO_STORE)
    response.set_cookie(SESSION_COOKIE, token, max_age=int(lifetime.total_seconds()), **_COOKIE_OPTIONS)
    return response


def check_password(
    body: PasswordRequest, *, start_otp: bool = False, code: str | None = None, remembered_cookie: str = "",
):
    if (not body.email.isascii() or not body.email.isprintable()
            or len(body.password.encode("utf-8")) > 1024):
        raise HTTPException(401, "Invalid sign-in", headers=NO_STORE)
    password_only = password_only_enabled()
    if not PASSWORD_SLOT.acquire(blocking=False):
        raise HTTPException(429, "Try again", headers={**NO_STORE, "Retry-After": "1"})
    try:
        with get_connection() as conn:
            profile = password_attempt(conn, body)
            if profile is not None:
                user_id, password_hash, subject = profile
                if owner_mfa_only_enabled() and native_owner_role(user_id, subject) is False:
                    token = issue_session(conn, user_id, _LIFETIME, regular_password=True)
                    if token is not None:
                        record_login(conn, user_id)
                    response = login_response(token, _LIFETIME)
                    response.delete_cookie(_OTP_COOKIE, **_COOKIE_OPTIONS)
                    return response

                # Starting a challenge does not spend a TOTP attempt. A separate
                # shared limit applies when the supplied TOTP is checked.
                if start_otp or password_only:
                    factor = conn.execute(
                        """
                        SELECT encrypted_secret, last_counter FROM public.native_auth_totp
                        WHERE user_id = %s AND last_counter IS NOT NULL
                        """,
                        (user_id,),
                    ).fetchone()
                    if factor is not None:
                        encrypted, last_counter = factor
                        if password_only:
                            token = password_session(conn, user_id, last_counter, password_only=True)
                            return login_response(token, _LIFETIME)
                        keys = totp_keys()
                        binding = browser_binding(user_id, password_hash, encrypted)
                        remaining = browser_lifetime(keys, remembered_cookie, binding)
                        if remaining:
                            lifetime = timedelta(seconds=remaining)
                            token = issue_session(conn, user_id, lifetime, remembered=True)
                            if token is not None:
                                record_login(conn, user_id)
                            response = login_response(token, lifetime)
                            response.delete_cookie(_OTP_COOKIE, **_COOKIE_OPTIONS)
                            return response
                        password_version = sha256(password_hash.encode()).hexdigest()
                        challenge = keys.encrypt(f"login:{user_id}:{last_counter}:{password_version}".encode("ascii"))
                        response = Response(status_code=202, headers=NO_STORE)
                        response.set_cookie(_OTP_COOKIE, challenge.decode("ascii"), max_age=_OTP_TTL, **_COOKIE_OPTIONS)
                        return response
                elif code is not None:
                    factor = login_attempt(conn, user_id=user_id)
                    if factor is not None:
                        _, _, encrypted, last_counter, counter = factor
                        matched = matching_counter(totp_keys(), user_id, encrypted, code, counter, last_counter)
                        if matched is not None:
                            token = password_session(conn, user_id, matched, password_only=False)
                            return login_response(token, _MFA_LIFETIME)
    finally:
        PASSWORD_SLOT.release()
    return login_response(None, _MFA_LIFETIME)


@router.post("/login", status_code=204, dependencies=[Depends(require_web_origin)])
def login(body: LoginRequest):
    return check_password(body, code=body.code)


@router.post("/login/start", status_code=202, dependencies=[Depends(require_web_origin)])
def start_login(body: PasswordRequest, request: Request):
    return check_password(body, start_otp=True, remembered_cookie=request.cookies.get(_REMEMBER_COOKIE, ""))


@router.post("/login/totp", status_code=204, dependencies=[Depends(require_web_origin)])
def confirm_login(body: BrowserConfirmation, request: Request):
    challenge = request.cookies.get(_OTP_COOKIE, "")
    expired = HTTPException(409, "Start sign-in again", headers=NO_STORE)
    if not challenge or len(challenge) > 512 or password_only_enabled():
        raise expired
    keys = totp_keys()
    try:
        purpose, user, counter, password_version = keys.decrypt(challenge, ttl=_OTP_TTL).decode("ascii").split(":")
        user_id, last_counter = int(user), int(counter)
    except (InvalidToken, ValueError):
        raise expired from None
    if purpose != "login":
        raise expired

    with get_connection() as conn:
        # The existing TOTP row lock serializes attempts. A successful code changes
        # its counter, which also invalidates every challenge issued for that counter.
        row = login_attempt(conn, user_id=user_id, last_counter=last_counter)
        if row is None:
            raise expired
        _, password_hash, encrypted, _, current_counter = row
        token = None
        if password_version == sha256(password_hash.encode()).hexdigest():
            matched = matching_counter(keys, user_id, encrypted, body.code, current_counter, last_counter)
            if matched is not None:
                token = password_session(conn, user_id, matched, password_only=False)
    response = login_response(token, _MFA_LIFETIME)
    response.delete_cookie(_OTP_COOKIE, **_COOKIE_OPTIONS)
    if body.remember:
        binding = browser_binding(user_id, password_hash, encrypted)
        expires = int(time()) + _REMEMBER_TTL
        ticket = keys.encrypt(f"{binding}:{expires}".encode("ascii")).decode("ascii")
        response.set_cookie(_REMEMBER_COOKIE, ticket, max_age=_REMEMBER_TTL, **_COOKIE_OPTIONS)
    return response


@recovery_bot_router.post("/password-recovery")
def issue_recovery(response: Response, telegram_id: int = Depends(bot_telegram_id)):
    response.headers.update(NO_STORE)
    with get_connection() as conn:
        account = conn.execute(
            """
            SELECT u.id, c.password_hash
            FROM public.users AS u JOIN public.native_auth_credentials AS c ON c.user_id = u.id
            WHERE u.telegram_id = %s AND u.is_active AND c.email_verified_at IS NOT NULL
            """,
            (telegram_id,),
        ).fetchone()
    if account is None:
        return {"token": None}
    user_id, password_hash = account
    version = sha256(password_hash.encode()).hexdigest()
    proof = f"recovery:{user_id}:{telegram_id}:{version}".encode("ascii")
    return {"token": totp_keys().encrypt(proof).decode("ascii")}


@router.post(
    "/password-recovery", status_code=204,
    dependencies=[Depends(require_web_origin), Depends(require_recovery)],
)
def finish_recovery(body: RecoveryRequest):
    expired = HTTPException(409, "Request a new recovery link", headers=NO_STORE)
    try:
        proof = totp_keys().decrypt(body.token.encode("ascii"), ttl=_RECOVERY_TTL).decode("ascii")
        purpose, user, telegram, version = proof.split(":")
        user_id, telegram_id = int(user), int(telegram)
    except (InvalidToken, ValueError):
        raise expired from None
    if purpose != "recovery":
        raise expired
    try:
        valid_password = len(body.password.encode("utf-8")) <= 1024
    except UnicodeEncodeError:
        valid_password = False
    if not valid_password:
        raise HTTPException(422, "Invalid password", headers=NO_STORE)
    if not PASSWORD_SLOT.acquire(blocking=False):
        raise HTTPException(429, "Try again", headers={**NO_STORE, "Retry-After": "1"})
    try:
        with get_connection() as conn:
            account = conn.execute(
                """
                SELECT password_hash FROM public.native_auth_credentials
                WHERE user_id = %s AND email_verified_at IS NOT NULL FOR UPDATE
                """,
                (user_id,),
            ).fetchone()
            # Changing the credential invalidates all links issued for the old hash.
            if account is None or sha256(account[0].encode()).hexdigest() != version:
                raise expired
            linked = conn.execute(
                "SELECT id FROM public.users WHERE id = %s AND telegram_id = %s AND is_active FOR UPDATE",
                (user_id, telegram_id),
            ).fetchone()
            if linked is None:
                raise expired
            conn.execute(
                """
                UPDATE public.native_auth_credentials
                SET password_hash = %s, password_attempts = 0, password_window_until = '-infinity'
                WHERE user_id = %s
                """,
                (hash_password(body.password), user_id),
            )
            conn.execute(
                """
                UPDATE public.native_auth_sessions SET revoked_at = statement_timestamp()
                WHERE (user_id = %s OR telegram_user_id = %s) AND revoked_at IS NULL
                """,
                (user_id, user_id),
            )
            conn.execute(
                """
                INSERT INTO public.audit_events (actor_id, action, request_id, result)
                VALUES (%s, 'auth.native.password_recovery', %s, 'allowed')
                """,
                (user_id, uuid4()),
            )
    finally:
        PASSWORD_SLOT.release()
    response = Response(status_code=204, headers=NO_STORE)
    for cookie in (SESSION_COOKIE, _OTP_COOKIE, _REMEMBER_COOKIE):
        response.delete_cookie(cookie, **_COOKIE_OPTIONS)
    return response


@router.get("/policy")
def login_policy(response: Response):
    response.headers.update(NO_STORE)
    policy = {"code_required": not password_only_enabled()}
    if telegram_login_enabled():
        policy["telegram_enabled"] = True
    if recovery_enabled():
        policy["telegram_recovery_enabled"] = True
    return policy


@router.get("/telegram")
def start_telegram():
    return begin_telegram_login()


@router.get("/telegram/callback")
def finish_telegram(request: Request):
    account = telegram_account(request)
    if account is None:
        return telegram_return(success=False)
    try:
        with get_connection() as conn:
            admit_telegram_profile(conn, account)
            user = conn.execute(
                "SELECT id FROM public.users WHERE telegram_id = %s AND is_active FOR UPDATE", (account,)
            ).fetchone()
            if user is None:
                conn.execute(
                    "INSERT INTO public.users (telegram_id) VALUES (%s) ON CONFLICT (telegram_id) DO NOTHING",
                    (account,),
                )
                user = conn.execute(
                    "SELECT id FROM public.users WHERE telegram_id = %s AND is_active FOR UPDATE", (account,)
                ).fetchone()
            token = issue_session(conn, user[0], _LIFETIME, telegram=True) if user else None
    except HTTPException:
        return telegram_return(success=False)
    response = telegram_return(success=token is not None)
    if token is not None:
        response.set_cookie(SESSION_COOKIE, token, max_age=int(_LIFETIME.total_seconds()), **_COOKIE_OPTIONS)
    return response


@router.get("/session")
def current_session(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Sign-in required", headers=NO_STORE)
    with get_connection() as conn:
        user_id = session_user_id(conn, token)
    if user_id is None:
        raise HTTPException(401, "Sign-in required", headers=NO_STORE)
    response.headers.update(NO_STORE)
    return {"user_id": user_id}


@router.post("/logout", status_code=204, dependencies=[Depends(require_web_origin)])
def logout(request: Request, forget_browser: bool = False):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with get_connection() as conn:
            revoke_session(conn, token)
    response = Response(status_code=204, headers=NO_STORE)
    response.delete_cookie(SESSION_COOKIE, **_COOKIE_OPTIONS)
    response.delete_cookie(_OTP_COOKIE, **_COOKIE_OPTIONS)
    if forget_browser:
        response.delete_cookie(_REMEMBER_COOKIE, **_COOKIE_OPTIONS)
    return response
