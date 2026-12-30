"""Persistence for opaque FinOps sessions. Callers establish identity first."""

import os
import re
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from secrets import token_urlsafe

from fastapi import HTTPException, Request
from psycopg import Connection

SESSION_COOKIE = "__Host-finops-session"
OWNER_PIN = Path(os.getenv("OWNER_PIN_FILE", "/vault/secrets/finops-owner.sha256"))


def owner_mfa_only_enabled() -> bool:
    return os.getenv("FINOPS_NATIVE_OWNER_MFA_ONLY") == "enabled"


def native_owner_role(user_id: int, subject, pin: Path | None = None) -> bool | None:
    try:
        binding = (pin or OWNER_PIN).with_name("native-owner.sha256").read_bytes().strip()
    except OSError:
        return None
    if not re.fullmatch(rb"[0-9a-f]{64}", binding):
        return None
    expected = sha256(f"finops-role-owner-v1|{user_id}|{subject}".encode())
    return compare_digest(binding, expected.hexdigest().encode())


def login_enabled_for_browser() -> bool:
    return os.getenv("FINOPS_NATIVE_LOGIN") == "enabled"


def password_only_enabled() -> bool:
    return os.getenv("FINOPS_NATIVE_PASSWORD_ONLY") == "enabled"


def telegram_login_enabled() -> bool:
    return bool(os.getenv("FINOPS_TELEGRAM_LOGIN") == "enabled"
                and login_enabled_for_browser()
                and os.getenv("FINOPS_TELEGRAM_CLIENT_ID")
                and os.getenv("FINOPS_TELEGRAM_CLIENT_SECRET"))


def require_web_origin(request: Request):
    allowed = os.getenv("FINOPS_NATIVE_WEB_ORIGIN", "https://app.sniper541.com")
    if not allowed.startswith("https://") or request.headers.getlist("origin") != [allowed]:
        raise HTTPException(403, "Invalid Web origin", headers={"Cache-Control": "private, no-store"})


_TOKEN_PATTERN = re.compile(r"(?:[nprt]\.)?[A-Za-z0-9_-]{43}")


def issue_session(
    conn: Connection, user_id: int, lifetime: timedelta, *, password_only: bool = False,
    telegram: bool = False, remembered: bool = False, regular_password: bool = False,
) -> str | None:
    """Issue a session for an active profile with the appropriate sign-in method."""
    if lifetime <= timedelta(0):
        raise ValueError("Session lifetime must be positive")

    prefix = ""
    if telegram:
        prefix = "t."
    elif password_only:
        prefix = "p."
    elif remembered:
        prefix = "r."
    elif regular_password:
        prefix = "n."
    token = prefix + token_urlsafe(32)
    digest = sha256(token.encode("ascii")).digest()
    if telegram:
        result = conn.execute(
            """
            INSERT INTO public.native_auth_sessions (token_digest, telegram_user_id, expires_at)
            SELECT %s, id, statement_timestamp() + %s
            FROM public.users
            WHERE id = %s AND is_active AND telegram_id IS NOT NULL
            """,
            (digest, lifetime, user_id),
        )
    else:
        result = conn.execute(
            """
            INSERT INTO public.native_auth_sessions (token_digest, user_id, expires_at)
            SELECT %s, u.id, statement_timestamp() + %s
            FROM public.users AS u
            JOIN public.native_auth_credentials AS c ON c.user_id = u.id
            WHERE u.id = %s AND u.is_active AND c.email_verified_at IS NOT NULL
            """,
            (digest, lifetime, user_id),
        )
    return token if result.rowcount == 1 else None


def session_identity(conn: Connection, token: str) -> tuple[int, int] | None:
    """Resolve a live session to the existing FinOps user ID."""
    if not _TOKEN_PATTERN.fullmatch(token):
        return None
    if token.startswith("p.") and not password_only_enabled():
        return None
    if token.startswith("n.") and not owner_mfa_only_enabled():
        return None
    if token.startswith("t.") and not telegram_login_enabled():
        return None

    row = conn.execute(
        """
        SELECT u.id, floor(extract(epoch FROM s.issued_at))::bigint, u.keycloak_sub
        FROM public.native_auth_sessions AS s
        JOIN public.users AS u ON u.id = COALESCE(s.telegram_user_id, s.user_id) AND u.is_active
        LEFT JOIN public.native_auth_credentials AS c ON c.user_id = s.user_id
        WHERE s.token_digest = %s AND s.revoked_at IS NULL
          AND s.expires_at > statement_timestamp()
          AND CASE WHEN %s THEN u.telegram_id IS NOT NULL
              AND (s.telegram_user_id IS NOT NULL OR c.email_verified_at IS NOT NULL)
              ELSE s.user_id IS NOT NULL AND c.email_verified_at IS NOT NULL
          END
        """,
        (sha256(token.encode("ascii")).digest(), token.startswith("t.")),
    ).fetchone()
    if row is None:
        return None
    user_id, issued_at, subject = row
    if token.startswith("n.") and native_owner_role(user_id, subject) is not False:
        return None
    return user_id, issued_at


def session_user_id(conn: Connection, token: str) -> int | None:
    identity = session_identity(conn, token)
    return identity[0] if identity else None


def revoke_session(conn: Connection, token: str) -> bool:
    """Revoke one session. Revoking again has no effect."""
    if not _TOKEN_PATTERN.fullmatch(token):
        return False

    result = conn.execute(
        """
        UPDATE public.native_auth_sessions SET revoked_at = statement_timestamp()
        WHERE token_digest = %s AND revoked_at IS NULL
        """,
        (sha256(token.encode("ascii")).digest(),),
    )
    return result.rowcount == 1
