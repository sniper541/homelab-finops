import asyncio
import time
import uuid

import pytest

from app.database import get_connection

pytestmark = pytest.mark.anyio


@pytest.fixture
def actors(users, issue_token, monkeypatch):
    monkeypatch.setenv("FINOPS_LINKING", "enabled")
    def web(sub=None, **claims):
        return {"Authorization": "Bearer " + issue_token(sub, sid=str(uuid.uuid4()),
                auth_time=int(time.time()), **claims)}
    def bot(tid):
        token = issue_token(azp="finops-bot", resource_access={"finops-api":{"roles":["telegram-bot"]}})
        return {"Authorization":"Bearer "+token, "X-Telegram-User-ID":str(tid)}
    with get_connection() as db:
        db.execute("UPDATE users SET keycloak_sub=NULL WHERE id=%s", (users[0]["id"],))
        db.execute("UPDATE users SET telegram_id=NULL WHERE id=%s", (users[1]["id"],))
    return web, bot


async def test_bot_owner(client, actors, users):
    web, bot = actors
    who = bot(10101)
    sub = str(uuid.uuid4())
    guest = web(sub)
    r = await client.post("/bot/link/start", headers=who)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    first = r.json()
    assert (await client.post("/link/accept", headers=web(users[1]["sub"]), json=first)).status_code == 409
    r = await client.post("/link/accept", headers=guest, json=first)
    assert r.status_code == 200
    second = r.json()
    assert first != second
    assert (await client.post("/link/accept", headers=web(), json=first)).status_code == 409
    assert (await client.get("/auth/me",headers=guest)).status_code == 403
    assert (await client.post("/bot/link/confirm", headers=bot(30303), json=second)).status_code == 409
    responses = await asyncio.gather(*(client.post("/bot/link/confirm", headers=who, json=second) for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [200,409]
    assert (await client.get("/auth/me",headers=guest)).json()["id"] == users[0]["id"]
    assert (await client.post("/bot/link/start", headers=who)).status_code == 409


async def test_web_owner_bound_session(client, actors, users):
    web, bot = actors
    who = web(users[1]["sub"])
    first = (await client.post("/link/start", headers=who)).json()
    assert (await client.post("/link/start", headers=who)).status_code == 409
    assert (await client.post("/link/accept", headers=web(), json=first)).status_code == 409
    assert (await client.post("/bot/link/accept", headers=bot(10101), json=first)).status_code == 409
    second = (await client.post("/bot/link/accept", headers=bot(33001), json=first)).json()
    other = web(users[1]["sub"])
    assert (await client.post("/link/confirm", headers=other, json=second)).status_code == 409
    assert (await client.post("/link/confirm", headers=who, json=first)).status_code == 409
    assert (await client.post("/link/confirm", headers=who, json=second)).status_code == 200
    assert (await client.get("/auth/me",headers=who)).json()["telegram_id"] == 33001
    with get_connection() as db:
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM identity_link_proofs").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM audit_events WHERE actor_id=%s", (users[1]["id"],)).fetchone()[0] == 3


@pytest.mark.parametrize("reason", ["cancel", "expiry", "disabled", "conflict"])
async def test_no_overwrite(client, actors, users, reason):
    web, bot = actors
    who = bot(10101)
    first = (await client.post("/bot/link/start", headers=who)).json()
    sub = str(uuid.uuid4())
    second = (await client.post("/link/accept", headers=web(sub), json=first)).json()
    if reason == "cancel":
        assert (await client.post("/bot/link/cancel", headers=who)).status_code == 200
        assert (await client.post("/bot/link/start", headers=who)).status_code == 409
    with get_connection() as db:
        if reason == "expiry":
            db.execute("UPDATE identity_link_proofs SET issued_at=now()-interval '4 min', expires_at=now()-interval '1 min'")
        if reason == "disabled":
            db.execute("UPDATE users SET is_active=false WHERE telegram_id=10101")
        if reason == "conflict":
            db.execute("INSERT INTO users(keycloak_sub) VALUES (%s)", (sub,))
    assert (await client.post("/bot/link/confirm", headers=who, json=second)).status_code == 409
    with get_connection() as db:
        assert db.execute("SELECT keycloak_sub FROM users WHERE telegram_id=10101").fetchone() == (None,)


async def test_boundaries(client, actors, issue_token, monkeypatch, users):
    web, bot = actors
    who = bot(10101)
    assert (await client.post("/bot/link/start", headers=web())).status_code == 403
    assert (await client.post("/link/start", headers=who)).status_code == 403
    assert (await client.post("/link/start", headers=web(azp="other"))).status_code == 403
    stale = issue_token(users[1]["sub"], sid="test", auth_time=int(time.time())-305)
    assert (await client.post("/link/start", headers={"Authorization":"Bearer "+stale})).status_code == 403
    assert (await client.post("/link/start")).status_code == 401
    first = (await client.post("/bot/link/start", headers=who)).json()
    invalid = first["code"] + "!"
    r = await client.post("/link/accept", headers=web(), json={"code":invalid})
    assert r.status_code == 422 and invalid not in r.text
    r = await client.post("/link/accept", headers=web(), json={**first,"telegram_id":1})
    assert r.status_code == 422
    with get_connection() as db:
        assert first["code"] not in str(db.execute("SELECT * FROM identity_link_proofs").fetchall())
    monkeypatch.delenv("FINOPS_LINKING")
    assert (await client.post("/link/accept",headers=web(),json=first)).status_code == 404


async def test_runtime_permissions(client, actors, users, monkeypatch):
    from app import link
    from contextlib import contextmanager
    with get_connection() as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='finops_runtime'").fetchone():
            pytest.skip("Optional runtime role fixture")
        db.execute("GRANT SELECT ON users TO finops_runtime")

    @contextmanager
    def limited():
        with get_connection() as db:
            db.execute("SET LOCAL ROLE finops_runtime")
            yield db

    monkeypatch.setattr(link, "get_connection", limited)
    web, bot = actors
    owner = bot(10101)
    first = (await client.post("/bot/link/start", headers=owner)).json()
    second = (await client.post("/link/accept", headers=web(), json=first)).json()
    assert (await client.post("/bot/link/confirm", headers=owner, json=second)).status_code == 200


async def test_native_web_uses_bound_subject(actors, users):
    from app.link import web
    from fastapi import HTTPException

    claims = dict(azp="finops-web", sid="local", auth_time=int(time.time()),
                  native_user_id=users[1]["id"], sub=str(uuid.uuid4()))
    assert web(claims).identity == str(users[1]["sub"])
    with pytest.raises(HTTPException) as denied:
        web(dict(claims, native_user_id=users[0]["id"]))
    assert denied.value.status_code == 403
