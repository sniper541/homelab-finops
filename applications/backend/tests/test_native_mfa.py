"""MFA enrollment over the real signed migration API."""
import time
from contextlib import contextmanager

import pyotp
import pytest
from cryptography.fernet import Fernet

from app import native_enrollment, native_mfa
from app.database import get_connection


@pytest.fixture
def migration_headers(monkeypatch, issue_token, users):
    monkeypatch.setenv("FINOPS_NATIVE_ENROLLMENT", "enabled")
    monkeypatch.setenv("FINOPS_TOTP_KEYS", Fernet.generate_key().decode("ascii"))
    token = issue_token(
        users[0]["sub"], email="mfa@example.test", email_verified=True,
        auth_time=int(time.time()), sid="old-browser-session", acr="2", amr=["pwd", "otp"],
    )
    @contextmanager
    def runtime_connection():
        with get_connection() as conn:
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'finops_runtime'").fetchone():
                conn.execute("SET LOCAL ROLE finops_runtime")
            yield conn

    monkeypatch.setattr(native_enrollment, "get_connection", runtime_connection)
    monkeypatch.setattr(native_mfa, "get_connection", runtime_connection)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_mfa_setup_requires_enrolled_profile_and_cannot_replace_factor(client, migration_headers, users):
    root = "/auth/migration"
    setup = f"{root}/totp/setup"
    assert (await client.post(setup, headers=migration_headers)).status_code == 409
    enrolled = await client.post(f"{root}/enroll", headers=migration_headers, json={"password": "test enrollment phrase"})
    assert enrolled.status_code == 204

    response = await client.post(setup, headers=migration_headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    secret = response.json()["secret"]
    assert pyotp.parse_uri(response.json()["uri"]).secret == secret
    assert (await client.post(setup, headers=migration_headers)).status_code == 409

    confirm = f"{root}/totp/confirm"
    data = {"code": pyotp.TOTP(secret).now()}
    response = await client.post(confirm, headers=migration_headers, json=data)
    assert response.status_code == 204
    assert (await client.post(confirm, headers=migration_headers, json=data)).status_code == 409
    assert (await client.post(setup, headers=migration_headers)).status_code == 409
    with get_connection() as conn:
        encrypted, counter = conn.execute(
            "SELECT encrypted_secret, last_counter FROM public.native_auth_totp WHERE user_id = %s",
            (users[0]["id"],),
        ).fetchone()
        assert secret.encode("ascii") not in encrypted
        assert counter is not None
        assert conn.execute(
            "SELECT count(*) FROM public.audit_events WHERE actor_id = %s AND action = 'auth.native.totp.enable'",
            (users[0]["id"],),
        ).fetchone() == (1,)


@pytest.mark.anyio
async def test_failed_attempts_survive_new_requests_and_expired_setup_can_restart(client, migration_headers, users):
    root = "/auth/migration"
    await client.post(f"{root}/enroll", headers=migration_headers, json={"password": "test enrollment phrase"})
    response = await client.post(f"{root}/totp/setup", headers=migration_headers)
    secret = response.json()["secret"]
    otp = pyotp.TOTP(secret)
    counter = int(time.time()) // 30
    possible = {otp.generate_otp(step) for step in range(counter - 2, counter + 4)}
    wrong = next(f"{i:06d}" for i in range(10) if f"{i:06d}" not in possible)
    for _ in range(5):
        response = await client.post(f"{root}/totp/confirm", headers=migration_headers, json={"code": wrong})
        assert response.status_code == 409

    response = await client.post(f"{root}/totp/confirm", headers=migration_headers, json={"code": otp.now()})
    assert response.status_code == 409
    with get_connection() as conn:
        assert conn.execute(
            "SELECT pending_attempts FROM public.native_auth_totp WHERE user_id = %s",
            (users[0]["id"],),
        ).fetchone() == (5,)
        conn.execute(
            "UPDATE public.native_auth_totp SET pending_until = now() WHERE user_id = %s",
            (users[0]["id"],),
        )
    restarted = await client.post(f"{root}/totp/setup", headers=migration_headers)
    assert restarted.status_code == 200
    assert restarted.json()["secret"] != secret


@pytest.mark.anyio
async def test_setup_fails_closed_without_key_or_recent_mfa(client, monkeypatch, issue_token, users):
    monkeypatch.setenv("FINOPS_NATIVE_ENROLLMENT", "enabled")
    monkeypatch.delenv("FINOPS_TOTP_KEYS", raising=False)
    claims = {"auth_time": int(time.time()), "sid": "old-browser-session"}
    token = issue_token(users[0]["sub"], **claims)
    setup = "/auth/migration/totp/setup"
    response = await client.post(setup, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    token = issue_token(users[0]["sub"], **claims, acr="2", amr=["pwd", "otp"])
    response = await client.post(setup, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
