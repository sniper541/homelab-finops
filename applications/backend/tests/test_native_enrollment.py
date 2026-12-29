from time import time

import pytest
from fastapi import HTTPException

from app.database import get_connection
from app.native_enrollment import EnrollmentUnavailable, enroll_from_keycloak
from app.passwords import verify_password


@pytest.fixture
def enrollment_claims(users):
    return {
        "sub": users[0]["sub"],
        "azp": "finops-web",
        "sid": "synthetic-web-session",
        "auth_time": int(time()),
        "email": "Test@Example.invalid",
        "email_verified": True,
    }


def test_enrollment_preserves_profile_and_cannot_replace_credential(users, enrollment_claims):
    user = users[0]
    password = "synthetic migration password"
    with get_connection() as conn:
        has_runtime = conn.execute(
            "SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime')"
        ).fetchone()[0]
        if has_runtime:
            conn.execute("SET LOCAL ROLE finops_runtime")
        assert enroll_from_keycloak(conn, enrollment_claims, password) == user["id"]
        with pytest.raises(EnrollmentUnavailable):
            enroll_from_keycloak(conn, enrollment_claims, "different migration password")
        with pytest.raises(EnrollmentUnavailable):
            enroll_from_keycloak(conn, {**enrollment_claims, "sub": users[1]["sub"]}, password)

    with get_connection() as conn:
        row = conn.execute("""
            SELECT u.telegram_id, u.keycloak_sub, c.email_normalized,
                   c.email_verified_at IS NOT NULL, c.password_hash
            FROM public.users AS u JOIN public.native_auth_credentials AS c ON c.user_id = u.id
            WHERE u.id = %s
        """, (user["id"],)).fetchone()
        assert row[:4] == (user["telegram_id"], user["sub"], "test@example.invalid", True)
        assert verify_password(password, row[4])
        assert conn.execute(
            "SELECT count(*) FROM public.audit_events WHERE actor_id = %s AND action = 'auth.native.enroll'",
            (user["id"],),
        ).fetchone() == (1,)


@pytest.mark.parametrize("override", [
    {"email_verified": False}, {"email_verified": "true"}, {"email": None}, {"act": {}},
    {"azp": "finops-bot"}, {"auth_time": 0},
])
def test_enrollment_rejects_insufficient_identity_proof(enrollment_claims, override):
    with get_connection() as conn:
        with pytest.raises((EnrollmentUnavailable, HTTPException)):
            enroll_from_keycloak(conn, {**enrollment_claims, **override}, "synthetic migration password")
        assert conn.execute("SELECT count(*) FROM public.native_auth_credentials").fetchone() == (0,)


def test_enrollment_rejects_disabled_profile(users, enrollment_claims):
    with get_connection() as conn:
        conn.execute("UPDATE public.users SET is_active = false WHERE id = %s", (users[0]["id"],))
        with pytest.raises(EnrollmentUnavailable):
            enroll_from_keycloak(conn, enrollment_claims, "synthetic migration password")


@pytest.mark.anyio
async def test_migration_endpoint_is_disabled_by_default(client, monkeypatch):
    monkeypatch.delenv("FINOPS_NATIVE_ENROLLMENT", raising=False)
    response = await client.post("/auth/migration/enroll", json={"password": "test enrollment phrase"})
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.anyio
async def test_migration_endpoint_requires_signed_web_identity(client, monkeypatch, issue_token, enrollment_claims):
    monkeypatch.setenv("FINOPS_NATIVE_ENROLLMENT", "enabled")
    url = "/auth/migration/enroll"
    body = {"password": "test enrollment phrase"}
    assert (await client.post(url, json=body)).status_code == 401

    claims = dict(enrollment_claims)
    sub = claims.pop("sub")
    token = issue_token(sub, **claims)
    assert (await client.post(url, headers={"Authorization": f"Bearer {token}"}, json=body)).status_code == 403
    token = issue_token(sub, **claims, acr="2", amr=["pwd", "otp"])
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.post(url, headers=headers, json={**body, "email": "other@example.test"})
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request"}

    response = await client.post(url, headers=headers, json=body)
    assert response.status_code == 204
    assert response.headers["cache-control"] == "no-store"
    assert (await client.post(url, headers=headers, json=body)).status_code == 409
