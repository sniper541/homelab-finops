"""Telegram OIDC sign-in and identity verification."""

from base64 import b64encode, urlsafe_b64encode
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException as HTTPClientError
from json import loads
import logging
import os
import re
from secrets import compare_digest, token_urlsafe
from urllib.parse import urlencode

import jwt
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse

from app.native_sessions import telegram_login_enabled

_LOGGER = logging.getLogger("uvicorn.error")

ISSUER = "https://oauth.telegram.org"
CALLBACK_PATH = "/auth/native/telegram/callback"
_TRANSACTION = "__Host-finops-telegram"
_TRANSACTION_SECONDS = 300
_TRANSACTION_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\.[A-Za-z0-9_-]{43}")
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
# Only server requests use the project-owned Worker. Authorization stays at Telegram.
_SERVER_HOST = "telegram-oauth-proxy.sniper28-06-541.workers.dev"
_CLIENT_HEADERS = {"User-Agent": "FinOps-OIDC/1.0", "Accept": "application/json"}
_JWKS = jwt.PyJWKClient(f"https://{_SERVER_HOST}/.well-known/jwks.json",
                      headers=_CLIENT_HEADERS, timeout=4)


class TelegramAccessLogFilter(logging.Filter):
    def filter(self, record):
        # Uvicorn includes the query string in its third access-log argument.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            if separator and path == CALLBACK_PATH:
                record.args = (*args[:2], path, *args[3:])
        return True


logging.getLogger("uvicorn.access").addFilter(TelegramAccessLogFilter())


def _callback_url() -> str:
    return os.getenv("FINOPS_TELEGRAM_API_ORIGIN", "https://api.sniper541.com") + CALLBACK_PATH


def begin_telegram_login() -> RedirectResponse:
    if not telegram_login_enabled():
        raise HTTPException(404, "Not found", headers=_HEADERS)
    state, verifier = token_urlsafe(32), token_urlsafe(32)
    challenge = urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    query = urlencode({
        "client_id": os.environ["FINOPS_TELEGRAM_CLIENT_ID"],
        "redirect_uri": _callback_url(),
        "response_type": "code",
        "scope": "openid profile",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    response = RedirectResponse(f"{ISSUER}/auth?{query}", headers=_HEADERS)
    response.set_cookie(_TRANSACTION, f"{state}.{verifier}", max_age=_TRANSACTION_SECONDS,
                        secure=True, httponly=True, samesite="lax")
    return response


def telegram_return(*, success: bool) -> RedirectResponse:
    origin = os.getenv("FINOPS_NATIVE_WEB_ORIGIN", "https://app.sniper541.com")
    response = RedirectResponse(origin + ("/" if success else "/?telegram=failed"), headers=_HEADERS)
    response.delete_cookie(_TRANSACTION, secure=True, httponly=True, samesite="lax")
    return response


def _exchange(code: str, verifier: str, client_id: str) -> str:
    credentials = f"{client_id}:{os.environ['FINOPS_TELEGRAM_CLIENT_SECRET']}".encode("utf-8")
    fields = urlencode({
        "grant_type": "authorization_code", "code": code, "redirect_uri": _callback_url(),
        "client_id": client_id, "code_verifier": verifier,
    })
    conn = HTTPSConnection(_SERVER_HOST, timeout=5)
    try:
        conn.request("POST", "/token", fields, {
            **_CLIENT_HEADERS,
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": "Basic " + b64encode(credentials).decode("ascii"),
        })
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Telegram authorization rejected")
        return loads(response.read(32769))["id_token"]
    finally:
        conn.close()


def telegram_account(request: Request) -> int | None:
    if not telegram_login_enabled():
        return None
    transaction = request.cookies.get(_TRANSACTION, "")
    states = request.query_params.getlist("state")
    codes = request.query_params.getlist("code")
    if (not _TRANSACTION_PATTERN.fullmatch(transaction) or len(states) != 1 or len(codes) != 1
            or not states[0].isascii() or not 1 <= len(codes[0]) <= 2048):
        _LOGGER.warning("Telegram sign-in: invalid callback")
        return None
    state, verifier = transaction.split(".")
    if not compare_digest(state, states[0]):
        _LOGGER.warning("Telegram sign-in: state mismatch")
        return None

    client_id = os.environ["FINOPS_TELEGRAM_CLIENT_ID"]
    try:
        token = _exchange(codes[0], verifier, client_id)
    except (OSError, HTTPClientError, ValueError, TypeError, KeyError):
        _LOGGER.warning("Telegram sign-in: token exchange failed")
        return None
    if not isinstance(token, str) or len(token) > 16384:
        _LOGGER.warning("Telegram sign-in: unexpected token response")
        return None
    try:
        claims = jwt.decode(token, _JWKS.get_signing_key_from_jwt(token).key, algorithms=["RS256"],
                            issuer=ISSUER, audience=client_id,
                            options={"require": ["sub", "exp", "iat", "id"], "strict_aud": True})
        account = claims["id"]
    except (OSError, HTTPClientError, ValueError, TypeError, KeyError, jwt.PyJWTError):
        _LOGGER.warning("Telegram sign-in: token validation failed")
        return None
    if isinstance(account, str) and re.fullmatch(r"[1-9][0-9]{0,18}", account):
        account = int(account)
    if type(account) is not int or not 0 < account < 2**63:
        _LOGGER.warning("Telegram sign-in: invalid account claim")
        return None
    return account
