"""Profile budgets are isolated and shared by linked clients."""
import asyncio

import pytest
from fastapi import HTTPException

from app import auth, period, profile_limits


def test_capacity_and_refill(monkeypatch):
    now = 0
    monkeypatch.setattr(profile_limits, "monotonic", lambda: now)
    limit = profile_limits.ProfileLimit(burst=2, per_minute=30, max_profiles=1)
    limit.check(100)
    limit.check(100)
    with pytest.raises(HTTPException) as limited:
        limit.check(100)
    assert limited.value.status_code == 429
    assert limited.value.headers["Retry-After"] == "2"
    with pytest.raises(HTTPException) as full:
        limit.check(200)
    assert full.value.status_code == 503
    now = 2
    limit.check(100)
    now = 6
    limit.check(200)


@pytest.mark.anyio
async def test_reports_share_budget_between_linked_web_and_bot(client, users, issue_token, monkeypatch):
    monkeypatch.setattr(period, "reports", profile_limits.ProfileLimit(burst=1, per_minute=1))
    web = {"Authorization": "Bearer " + issue_token(users[0]["sub"])}
    other = {"Authorization": "Bearer " + issue_token(users[1]["sub"])}
    bot_token = issue_token(azp=auth.BOT_CLIENT_ID,
                            resource_access={auth.KEYCLOAK_AUDIENCE: {"roles": ["telegram-bot"]}})
    bot = {"Authorization": "Bearer " + bot_token, "X-Telegram-User-ID": str(users[0]["telegram_id"])}
    path = "/reports/period?period=day"

    assert (await client.get(path, headers=web)).status_code == 200
    limited = await client.get("/bot" + path, headers=bot)
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "60"
    assert (await client.get(path, headers=other)).status_code == 200
    assert (await client.get("/auth/me", headers=web)).status_code == 200


@pytest.mark.anyio
async def test_profile_budget_rejects_with_cors(client, users, issue_token, monkeypatch):
    monkeypatch.setattr(auth, "profile_requests", profile_limits.ProfileLimit(burst=1, per_minute=1))
    origin = "https://app.sniper541.com"
    headers = {"Authorization": "Bearer " + issue_token(users[0]["sub"]), "Origin": origin}
    assert (await client.get("/auth/me", headers=headers)).status_code == 200
    limited = await client.get("/auth/me", headers=headers)
    assert limited.status_code == 429
    assert limited.headers["access-control-allow-origin"] == origin
    assert "retry-after" in limited.headers["access-control-expose-headers"].lower()
    assert (await client.get("/auth/me")).status_code == 401


@pytest.mark.anyio
async def test_registration_quota_and_lock_preserve_existing_profiles(client, users, issue_token, monkeypatch):
    from app import registration
    from app.database import get_connection

    monkeypatch.setattr(registration, "REGISTRATIONS_PER_HOUR", 1)
    token = issue_token(azp=auth.BOT_CLIENT_ID,
                        resource_access={auth.KEYCLOAK_AUDIENCE: {"roles": ["telegram-bot"]}})

    async def register(telegram_id):
        return await client.post("/bot/users/register", json={},
                                 headers={"Authorization": "Bearer " + token,
                                          "X-Telegram-User-ID": str(telegram_id)})

    with get_connection() as db:
        db.execute("UPDATE users SET created_at=now()-interval '2 hours'")
    with get_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended('finops:telegram-registration', 0))")
        assert (await register(users[0]["telegram_id"])).status_code == 200
        busy = await register(30303)
        assert busy.status_code == 429
        assert busy.headers["Retry-After"] == "2"

    first = await register(30303)
    assert first.status_code == 200
    assert (await register(30303)).json()["id"] == first.json()["id"]
    limited = await register(40404)
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"
    assert (await register(users[1]["telegram_id"])).status_code == 200


@pytest.mark.anyio
async def test_registration_burst_respects_shared_quota(client, users, issue_token, monkeypatch):
    from app import registration
    from app.database import get_connection

    monkeypatch.setattr(registration, "REGISTRATIONS_PER_HOUR", 3)
    token = issue_token(azp=auth.BOT_CLIENT_ID,
                        resource_access={auth.KEYCLOAK_AUDIENCE: {"roles": ["telegram-bot"]}})
    with get_connection() as db:
        db.execute("UPDATE users SET created_at=now()-interval '2 hours'")

    async def register(telegram_id):
        return await client.post("/bot/users/register", json={},
                                 headers={"Authorization": "Bearer " + token,
                                          "X-Telegram-User-ID": str(telegram_id)})

    candidates = list(range(30300, 30308))
    responses = await asyncio.gather(*(register(candidate) for candidate in candidates * 2))
    assert {response.status_code for response in responses} == {200, 429}
    successful = {}
    for candidate, response in zip(candidates * 2, responses):
        if response.status_code == 200:
            assert response.json()["id"] == successful.setdefault(candidate, response.json()["id"])
        else:
            assert response.headers["Retry-After"] in {"2", "60"}

    # Requests racing for the global admission lock can retry after it is released.
    for candidate in candidates:
        response = await register(candidate)
        if response.status_code == 200:
            assert response.json()["id"] == successful.setdefault(candidate, response.json()["id"])
        else:
            assert response.status_code == 429
            assert response.headers["Retry-After"] == "60"
    assert len(successful) == 3
    with get_connection() as db:
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == len(users) + 3


@pytest.mark.anyio
async def test_validation_does_not_reflect_untrusted_input(client, users, issue_token):
    headers = {"Authorization": "Bearer " + issue_token(users[0]["sub"])}
    response = await client.post("/transactions", headers=headers,
                                 json={"category_id": 1, "amount": "private-synthetic-value"})
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request"}
    assert response.headers["cache-control"] == "no-store"
