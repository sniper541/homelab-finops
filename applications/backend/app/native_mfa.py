"""Set up a FinOps authenticator during an authenticated Keycloak migration."""
import os
from hmac import compare_digest
from uuid import uuid4

import pyotp
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field

from app.auth import verify_access_token
from app.database import get_connection
from app.link import PrivateRoute
from app.native_enrollment import NO_STORE, enrollment_enabled, migration_mfa_subject

router = APIRouter(
    prefix="/auth/migration",
    dependencies=[Depends(enrollment_enabled)],
    route_class=PrivateRoute,
)


def totp_keys() -> MultiFernet:
    keys = os.getenv("FINOPS_TOTP_KEYS", "").split(",")
    try:
        return MultiFernet([Fernet(key.strip().encode("ascii")) for key in keys])
    except ValueError:
        raise HTTPException(503, "Authenticator unavailable", headers=NO_STORE) from None


def start_setup(conn: Connection, subject: str, keys: MultiFernet) -> dict[str, str] | None:
    profile = conn.execute(
        """
        SELECT u.id FROM public.users AS u
        JOIN public.native_auth_credentials AS c ON c.user_id = u.id
        WHERE u.keycloak_sub = %s AND u.is_active AND c.email_verified_at IS NOT NULL
        FOR UPDATE OF u
        """,
        (subject,),
    ).fetchone()
    if not profile:
        return None

    user_id = profile[0]
    secret = pyotp.random_base32()
    encrypted = keys.encrypt(f"{user_id}:{secret}".encode("ascii"))
    inserted = conn.execute(
        """
        INSERT INTO public.native_auth_totp (user_id, encrypted_secret, pending_until)
        VALUES (%s, %s, statement_timestamp() + interval '10 minutes')
        ON CONFLICT (user_id) DO UPDATE SET
          encrypted_secret = EXCLUDED.encrypted_secret,
          pending_until = EXCLUDED.pending_until,
          pending_attempts = 0
        WHERE native_auth_totp.last_counter IS NULL
          AND native_auth_totp.pending_until <= statement_timestamp()
        """,
        (user_id, encrypted),
    )
    if inserted.rowcount != 1:
        return None
    otp = pyotp.TOTP(secret)
    return {
        "secret": secret,
        "uri": otp.provisioning_uri(name=f"FinOps {user_id}", issuer_name="FinOps"),
    }


def matching_counter(
    keys: MultiFernet, user_id: int, encrypted: bytes, code: str, counter: int, last_counter: int = -1,
) -> int | None:
    try:
        owner, secret = keys.decrypt(encrypted).decode("ascii").split(":", 1)
    except (InvalidToken, ValueError):
        raise HTTPException(503, "Authenticator unavailable", headers=NO_STORE) from None
    if owner != str(user_id):
        raise HTTPException(503, "Authenticator unavailable", headers=NO_STORE)
    otp = pyotp.TOTP(secret)
    for step in (counter + 1, counter, counter - 1):
        if step > last_counter and compare_digest(otp.generate_otp(step), code):
            return step
    return None


def confirm_setup(conn: Connection, subject: str, code: str, keys: MultiFernet) -> bool:
    # Updating the attempt counter locks this factor across API replicas. It is
    # committed even when the code does not match.
    row = conn.execute(
        """
        UPDATE public.native_auth_totp AS t
        SET pending_attempts = t.pending_attempts + 1
        FROM public.users AS u, public.native_auth_credentials AS c
        WHERE t.user_id = u.id AND t.user_id = c.user_id
          AND u.keycloak_sub = %s AND u.is_active AND c.email_verified_at IS NOT NULL
          AND t.last_counter IS NULL AND t.pending_until > statement_timestamp()
          AND t.pending_attempts < 5
        RETURNING t.user_id, t.encrypted_secret,
                  floor(extract(epoch FROM statement_timestamp()) / 30)::bigint
        """,
        (subject,),
    ).fetchone()
    if not row:
        return False

    user_id, encrypted, counter = row
    matched = matching_counter(keys, user_id, encrypted, code, counter)
    if matched is None:
        return False
    conn.execute(
        "UPDATE public.native_auth_totp SET last_counter = %s WHERE user_id = %s",
        (matched, user_id),
    )
    conn.execute(
        """
        INSERT INTO public.audit_events (actor_id, action, request_id, result)
        VALUES (%s, 'auth.native.totp.enable', %s, 'allowed')
        """,
        (user_id, uuid4()),
    )
    return True


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=r"^[0-9]{6}$", repr=False)


@router.post("/totp/setup")
def setup_route(response: Response, claims: dict = Depends(verify_access_token)):
    subject = migration_mfa_subject(claims)
    keys = totp_keys()
    with get_connection() as conn:
        result = start_setup(conn, subject, keys)
    if result is None:
        raise HTTPException(409, "Authenticator setup unavailable", headers=NO_STORE)
    response.headers.update(NO_STORE)
    return result


@router.post("/totp/confirm", status_code=204)
def confirm_route(body: Confirmation, claims: dict = Depends(verify_access_token)):
    subject = migration_mfa_subject(claims)
    keys = totp_keys()
    with get_connection() as conn:
        confirmed = confirm_setup(conn, subject, body.code, keys)
    if not confirmed:
        raise HTTPException(409, "Authenticator confirmation unavailable", headers=NO_STORE)
    return Response(status_code=204, headers=NO_STORE)
