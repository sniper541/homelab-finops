"""A short, revocable session scoped to the Telegram WebView."""
import os
import re
from hashlib import sha256

MINIAPP_COOKIE = "__Host-finops-miniapp"
MINIAPP_HEADER = "X-FinOps-MiniApp"
MINIAPP_CLIENT = "finops-miniapp"
SESSION_SECONDS = 1800
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def miniapp_enabled():
    return os.getenv("FINOPS_MINIAPP") == "enabled"


def token_digest(token):
    if token and _TOKEN.fullmatch(token):
        return sha256(token.encode("ascii")).digest()
    return None


def miniapp_identity(conn, token, launch_digest=None):
    digest = token_digest(token)
    if digest is None:
        return None
    return conn.execute("""
        SELECT u.id, floor(extract(epoch FROM s.issued_at))::bigint
        FROM public.miniapp_sessions s
        JOIN public.users u ON u.id = s.user_id AND u.telegram_id = s.telegram_id AND u.is_active
        WHERE s.token_digest = %s AND s.revoked_at IS NULL
          AND s.expires_at > statement_timestamp()
          AND (%s::bytea IS NULL OR s.launch_digest = %s)
        """, (digest, launch_digest, launch_digest)).fetchone()


def revoke_miniapp(conn, token):
    digest = token_digest(token)
    if digest is not None:
        conn.execute("""
            UPDATE public.miniapp_sessions SET revoked_at = statement_timestamp()
            WHERE token_digest = %s AND revoked_at IS NULL
            """, (digest,))
