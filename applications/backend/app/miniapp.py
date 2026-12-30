"""Accept Telegram-signed launch data without exposing the bot token."""
import json
import re
from base64 import urlsafe_b64decode
from hashlib import sha256
from secrets import token_urlsafe
from time import time
from urllib.parse import parse_qsl

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.database import get_connection
from app.link import PrivateRoute
from app.miniapp_session import (
    MINIAPP_COOKIE, SESSION_SECONDS, miniapp_enabled, miniapp_identity, revoke_miniapp, token_digest,
)
from app.native_enrollment import NO_STORE
from app.native_sessions import require_web_origin
from app.registration import admit_telegram_profile

BOT_ID = 8805054654
TELEGRAM_KEY = Ed25519PublicKey.from_public_bytes(
    bytes.fromhex("e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d")
)
_COOKIE = {"secure": True, "httponly": True, "samesite": "strict"}


def enabled():
    if not miniapp_enabled():
        raise HTTPException(404, "Not found", headers=NO_STORE)


router = APIRouter(
    prefix="/auth/miniapp", dependencies=[Depends(enabled), Depends(require_web_origin)], route_class=PrivateRoute,
)


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    init_data: str = Field(min_length=1, max_length=8192, repr=False)


def signed_launch(raw, *, fresh=True):
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=24)
        fields = dict(pairs)
        if len(pairs) != len(fields) or any(
            not re.fullmatch(r"[a-z][a-z0-9_]*", key) or "\n" in value or "\r" in value
            for key, value in pairs
        ):
            raise ValueError
        signature = fields.pop("signature")
        if not re.fullmatch(r"[A-Za-z0-9_-]{86}(?:==)?", signature):
            raise ValueError
        fields.pop("hash", None)
        message = "\n".join([f"{BOT_ID}:WebAppData", *(f"{key}={fields[key]}" for key in sorted(fields))]).encode()
        TELEGRAM_KEY.verify(urlsafe_b64decode(signature.rstrip("=") + "=="), message)
        auth_date = fields["auth_date"]
        if not re.fullmatch(r"[0-9]{1,12}", auth_date):
            raise ValueError
        age = time() - int(auth_date)
        if age < -30 or (fresh and age > 300):
            raise ValueError
        user = json.loads(fields["user"])
        if not isinstance(user, dict):
            raise ValueError
        account = user.get("id")
        if type(account) is not int or not 1 <= account < 2**52 or user.get("is_bot", False) is not False:
            raise ValueError
        return account, sha256(message).digest()
    except (InvalidSignature, ValueError, UnicodeError, KeyError, TypeError, RecursionError):
        raise HTTPException(401, "Telegram launch unavailable", headers=NO_STORE) from None


@router.post("/launch", status_code=204)
def launch(body: Launch, request: Request):
    account, nonce = signed_launch(body.init_data)
    previous = request.cookies.get(MINIAPP_COOKIE)
    token = token_urlsafe(32)
    with get_connection() as conn:
        admit_telegram_profile(conn, account)
        conn.execute("""
            INSERT INTO public.users (telegram_id)
            SELECT %s WHERE NOT EXISTS (SELECT 1 FROM public.users WHERE telegram_id = %s)
            ON CONFLICT (telegram_id) DO NOTHING
            """, (account, account))
        accepted = conn.execute("""
            INSERT INTO public.miniapp_sessions (launch_digest, token_digest, user_id, telegram_id, expires_at)
            SELECT %s, %s, id, %s, statement_timestamp() + make_interval(secs => %s)
            FROM public.users WHERE telegram_id = %s AND is_active FOR SHARE
            ON CONFLICT (launch_digest) DO NOTHING
            """, (nonce, token_digest(token), account, SESSION_SECONDS, account))
        if accepted.rowcount != 1:
            raise HTTPException(409, "Telegram launch unavailable", headers=NO_STORE)
        revoke_miniapp(conn, previous)
        conn.execute("""
            DELETE FROM public.miniapp_sessions WHERE launch_digest IN (
                SELECT launch_digest FROM public.miniapp_sessions
                WHERE expires_at <= statement_timestamp() ORDER BY expires_at LIMIT 100 FOR UPDATE SKIP LOCKED
            )
            """)
    response = Response(status_code=204, headers=NO_STORE)
    response.set_cookie(MINIAPP_COOKIE, token, max_age=SESSION_SECONDS, **_COOKIE)
    return response


@router.post("/resume", status_code=204)
def resume(body: Launch, request: Request):
    _, nonce = signed_launch(body.init_data, fresh=False)
    with get_connection() as conn:
        if miniapp_identity(conn, request.cookies.get(MINIAPP_COOKIE), nonce) is None:
            raise HTTPException(401, "Telegram launch unavailable", headers=NO_STORE)
    return Response(status_code=204, headers=NO_STORE)


@router.post("/logout", status_code=204)
def logout(request: Request):
    with get_connection() as conn:
        revoke_miniapp(conn, request.cookies.get(MINIAPP_COOKIE))
    response = Response(status_code=204, headers=NO_STORE)
    response.delete_cookie(MINIAPP_COOKIE, **_COOKIE)
    return response
