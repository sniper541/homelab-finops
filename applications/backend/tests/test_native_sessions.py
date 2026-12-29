from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe

import pytest
from psycopg.errors import InsufficientPrivilege

from app.database import get_connection
from app.native_sessions import issue_session, revoke_session, session_user_id
from app.passwords import hash_password


def _use_runtime_if_available(conn):
    available = conn.execute(
        "SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime')"
    ).fetchone()[0]
    if available:
        conn.execute("SET LOCAL ROLE finops_runtime")
    return available


@pytest.fixture
def native_user(users):
    user = users[0]
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO public.native_auth_credentials
                (user_id, email_normalized, email_verified_at, password_hash)
            VALUES (%s, 'test@example.invalid', now(), %s)
            """,
            (user["id"], hash_password("synthetic test password")),
        )
    return user["id"]


@pytest.fixture
def native_token(native_user):
    with get_connection() as conn:
        _use_runtime_if_available(conn)
        token = issue_session(conn, native_user, timedelta(minutes=5))
    assert token is not None
    return token


def test_round_trip_and_revocation_across_transactions(native_user, native_token):
    with get_connection() as conn:
        assert conn.execute(
            "SELECT token_digest FROM public.native_auth_sessions WHERE user_id = %s",
            (native_user,),
        ).fetchone() == (sha256(native_token.encode("ascii")).digest(),)
        _use_runtime_if_available(conn)
        assert session_user_id(conn, native_token) == native_user
        assert session_user_id(conn, token_urlsafe(32)) is None
        assert session_user_id(conn, "bad token") is None
        assert revoke_session(conn, native_token)
        assert not revoke_session(conn, native_token)

    with get_connection() as conn:
        _use_runtime_if_available(conn)
        assert session_user_id(conn, native_token) is None


@pytest.mark.parametrize("change", ["expired", "disabled", "unverified", "deleted"])
def test_session_denied_when_no_longer_valid(native_user, native_token, change):
    with get_connection() as conn:
        if change == "expired":
            conn.execute("""
                UPDATE public.native_auth_sessions
                SET issued_at = now() - interval '2 hours', expires_at = now() - interval '1 hour'
                WHERE user_id = %s
            """, (native_user,))
        elif change == "disabled":
            conn.execute("UPDATE public.users SET is_active = false WHERE id = %s", (native_user,))
        elif change == "unverified":
            conn.execute("""
                UPDATE public.native_auth_credentials SET email_verified_at = NULL WHERE user_id = %s
            """, (native_user,))
        else:
            conn.execute("DELETE FROM public.native_auth_credentials WHERE user_id = %s", (native_user,))
        _use_runtime_if_available(conn)
        assert session_user_id(conn, native_token) is None
        if change != "expired":
            assert issue_session(conn, native_user, timedelta(minutes=5)) is None


def test_runtime_cannot_replace_password_hashes(native_user):
    with get_connection() as conn:
        if not _use_runtime_if_available(conn):
            pytest.skip("Optional runtime role")
        with pytest.raises(InsufficientPrivilege), conn.transaction():
            conn.execute("UPDATE public.native_auth_credentials SET password_hash = password_hash WHERE user_id = %s",
                         (native_user,))
