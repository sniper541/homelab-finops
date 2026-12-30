"""Synthetic signed launches against the real API and PostgreSQL."""
import asyncio
import json
from base64 import urlsafe_b64encode
from contextlib import contextmanager
from time import time
from urllib.parse import parse_qsl, urlencode
from uuid import uuid4

import httpx2
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import miniapp
from app.database import get_connection
from app.main import app
from app.miniapp_session import MINIAPP_COOKIE, MINIAPP_HEADER

_ORIGIN = {"Origin": "https://test.invalid"}
_MINI = {**_ORIGIN, MINIAPP_HEADER: "1"}
_ROOT = "/auth/miniapp"


@pytest.fixture
def signed(monkeypatch, users):
    monkeypatch.setenv("FINOPS_MINIAPP", "enabled")
    monkeypatch.setenv("FINOPS_NATIVE_WEB_ORIGIN", _ORIGIN["Origin"])
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(miniapp, "TELEGRAM_KEY", key.public_key())

    @contextmanager
    def runtime_connection():
        with get_connection() as conn:
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'finops_runtime'").fetchone():
                conn.execute("SET LOCAL ROLE finops_runtime")
            yield conn

    monkeypatch.setattr(miniapp, "get_connection", runtime_connection)

    def form(account=None, *, offset=0, bot=miniapp.BOT_ID):
        fields = {
            "user": json.dumps({"id": users[0]["telegram_id"] if account is None else account}),
            "auth_date": str(int(time()) + offset),
            "query_id": uuid4().hex,
        }
        check = "\n".join([f"{bot}:WebAppData", *(f"{name}={fields[name]}" for name in sorted(fields))])
        signature = urlsafe_b64encode(key.sign(check.encode())).decode().rstrip("=")
        return urlencode({**fields, "signature": signature, "hash": "unused"})

    return form


async def post(client, route, proof):
    return await client.post(f"{_ROOT}/{route}", json={"init_data": proof}, headers=_ORIGIN)


@pytest.mark.anyio
async def test_miniapp_resume_replay_and_cookie_isolation(client, signed, users, issue_token):
    proof = signed()
    result = await post(client, "launch", proof)
    assert result.status_code == 204
    assert "no-store" in result.headers["cache-control"]
    assert all(flag in result.headers["set-cookie"] for flag in (
        MINIAPP_COOKIE + "=", "Secure", "HttpOnly", "SameSite=strict", "Max-Age=1800",
    ))
    assert (await post(client, "resume", proof)).status_code == 204
    reordered = urlencode(list(reversed(parse_qsl(proof))))
    assert (await post(client, "launch", reordered)).status_code == 409
    assert (await post(client, "resume", signed(users[1]["telegram_id"]))).status_code == 401
    assert (await client.get("/wallets/totals")).status_code == 401
    assert (await client.get("/wallets/totals", headers=_MINI)).status_code == 200
    assert (await client.get("/me/preferences", headers=_MINI)).status_code == 200
    assert (await client.get("/auth/me", headers=_MINI)).json()["telegram_id"] == users[0]["telegram_id"]
    assert (await client.get("/admin/session-check", headers=_MINI)).status_code == 403
    assert (await client.get("/wallets/totals", headers={MINIAPP_HEADER: "1"})).status_code == 403
    assert (await client.get("/auth/me", headers={
        "Authorization": "Bearer " + issue_token(users[1]["sub"]),
    })).json()["telegram_id"] == users[1]["telegram_id"]

    token = client.cookies.get(MINIAPP_COOKIE)
    switched = signed(users[1]["telegram_id"])
    assert (await post(client, "launch", switched)).status_code == 204
    assert (await client.get("/auth/me", headers=_MINI)).json()["telegram_id"] == users[1]["telegram_id"]
    assert (await post(client, "resume", proof)).status_code == 401
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="https://test.invalid") as old:
        old.cookies.set(MINIAPP_COOKIE, token)
        assert (await old.get("/wallets/totals", headers=_MINI)).status_code == 401
    assert (await client.post(f"{_ROOT}/logout", headers=_ORIGIN)).status_code == 204
    assert (await post(client, "resume", switched)).status_code == 401
    assert (await post(client, "launch", switched)).status_code == 409


@pytest.mark.anyio
async def test_bad_launches_are_private_and_rejected(client, signed, users, monkeypatch):
    proof = signed()
    requests = [
        proof + "&query_id=duplicate",
        proof.replace(str(users[0]["telegram_id"]), str(users[1]["telegram_id"])),
        signed(offset=-600),
        signed(offset=120),
        signed(bot=miniapp.BOT_ID + 1),
        signed(account=True),
    ]
    assert (await client.post(f"{_ROOT}/launch", json={"init_data": proof})).status_code == 403
    for invalid in requests:
        result = await post(client, "launch", invalid)
        assert result.status_code == 401
        assert "no-store" in result.headers["cache-control"]
        assert invalid not in result.text
    result = await client.post(f"{_ROOT}/launch", headers=_ORIGIN, json={"init_data": {"private": proof}})
    assert result.status_code == 422 and proof not in result.text
    monkeypatch.delenv("FINOPS_MINIAPP")
    assert (await post(client, "launch", proof)).status_code == 404


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["disabled", "telegram_changed", "expired"])
async def test_current_binding_is_required(client, signed, users, change):
    proof = signed()
    assert (await post(client, "launch", proof)).status_code == 204
    uid = users[0]["id"]
    with get_connection() as conn:
        if change == "disabled":
            conn.execute("UPDATE public.users SET is_active = false WHERE id = %s", (uid,))
        elif change == "telegram_changed":
            conn.execute("UPDATE public.users SET telegram_id = 60606 WHERE id = %s", (uid,))
        else:
            conn.execute("""UPDATE public.miniapp_sessions SET issued_at = now() - interval '1 hour',
                         expires_at = now() - interval '1 minute' WHERE user_id = %s""", (uid,))
    assert (await client.get("/wallets/totals", headers=_MINI)).status_code == 401
    assert (await post(client, "resume", proof)).status_code == 401
    if change == "disabled":
        assert (await post(client, "launch", signed())).status_code == 403


@pytest.mark.anyio
async def test_concurrent_launch_and_registration_policy(signed):
    account = 30303
    proof = signed(account)
    transport = httpx2.ASGITransport(app=app)
    async with (
        httpx2.AsyncClient(transport=transport, base_url="https://test.invalid") as a,
        httpx2.AsyncClient(transport=transport, base_url="https://test.invalid") as b,
    ):
        with get_connection() as conn:
            conn.execute("UPDATE public.profile_controls SET registration = false")
        try:
            assert (await post(a, "launch", proof)).status_code == 403
        finally:
            with get_connection() as conn:
                conn.execute("UPDATE public.profile_controls SET registration = true")
        results = await asyncio.gather(post(a, "launch", proof), post(b, "launch", proof))
        assert sorted(result.status_code for result in results) in ([204, 409], [204, 429])
        with get_connection() as conn:
            assert conn.execute("SELECT count(*) FROM public.users WHERE telegram_id = %s", (account,)).fetchone() == (1,)
            assert conn.execute("SELECT count(*) FROM public.miniapp_sessions WHERE telegram_id = %s", (account,)).fetchone() == (1,)
        # Once the profile is present, all replicas report a consumed launch.
        assert (await post(b, "launch", proof)).status_code == 409
