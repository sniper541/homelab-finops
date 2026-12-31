"""Native browser login, origin enforcement, expiration and revocation."""
import time
from contextlib import contextmanager

import pyotp
import pytest
from cryptography.fernet import Fernet

from app import native_login
from app.database import get_connection
from app.passwords import hash_password

_ROOT = "/auth/native"
_ORIGIN = {"Origin": "https://test.invalid"}
_PASSWORD = "test enrollment phrase"
_EMAIL = "native@example.test"


@pytest.fixture
def login_data(monkeypatch, users):
    monkeypatch.setenv("FINOPS_NATIVE_LOGIN", "enabled")
    monkeypatch.setenv("FINOPS_NATIVE_WEB_ORIGIN", _ORIGIN["Origin"])
    key = Fernet.generate_key()
    monkeypatch.setenv("FINOPS_TOTP_KEYS", key.decode("ascii"))
    user_id = users[0]["id"]
    secret = pyotp.random_base32()
    encrypted = Fernet(key).encrypt(f"{user_id}:{secret}".encode("ascii"))

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO public.native_auth_credentials (user_id, email_normalized, email_verified_at, password_hash)
            VALUES (%s, %s, now(), %s)
            """,
            (user_id, _EMAIL, hash_password(_PASSWORD)),
        )
        conn.execute(
            """
            INSERT INTO public.native_auth_totp (user_id, encrypted_secret, pending_until, last_counter)
            VALUES (%s, %s, now(), %s)
            """,
            (user_id, encrypted, int(time.time()) // 30 - 2),
        )

    @contextmanager
    def runtime_connection():
        with get_connection() as conn:
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'finops_runtime'").fetchone():
                conn.execute("SET LOCAL ROLE finops_runtime")
            yield conn

    monkeypatch.setattr(native_login, "get_connection", runtime_connection)
    return user_id, pyotp.TOTP(secret)


@pytest.mark.anyio
async def test_login_cookie_origin_and_logout(client, login_data):
    user_id, otp = login_data
    url = f"{_ROOT}/login"
    data = {"email": _EMAIL.upper(), "password": _PASSWORD, "code": otp.now()}
    assert (await client.post(url, json=data)).status_code == 403
    assert (await client.post(url, json=data, headers={"Origin": "https://wrong.invalid"})).status_code == 403
    assert (await client.get(f"{_ROOT}/session")).status_code == 401

    response = await client.post(url, headers=_ORIGIN, json=data)
    assert response.status_code == 204
    assert response.headers["cache-control"] == "no-store"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-finops-session=")
    assert all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"))
    assert "Domain=" not in cookie
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": user_id}
    assert (await client.get("/wallets/totals", headers=_ORIGIN)).status_code == 200
    assert (await client.get("/me/preferences", headers=_ORIGIN)).status_code == 200
    assert (await client.put("/me/preferences", json={})).status_code == 403
    assert (await client.get("/wallets/totals", headers={**_ORIGIN, "Authorization": "Bearer invalid"})).status_code == 401
    assert (await client.post(url, headers=_ORIGIN, json=data)).status_code == 401
    assert (await client.post(f"{_ROOT}/logout")).status_code == 403

    response = await client.post(f"{_ROOT}/logout", headers=_ORIGIN)
    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    client.cookies.set("__Host-finops-session", cookie.split(";", 1)[0].split("=", 1)[1])
    assert (await client.get("/wallets/totals", headers=_ORIGIN)).status_code == 401
    assert (await client.get(f"{_ROOT}/session")).status_code == 401


@pytest.mark.anyio
async def test_two_step_login_issues_week_session_only_after_totp(client, login_data, monkeypatch):
    user_id, otp = login_data
    start = f"{_ROOT}/login/start"
    confirm = f"{_ROOT}/login/totp"
    credentials = {"email": _EMAIL, "password": _PASSWORD}
    assert (await client.post(start, json=credentials)).status_code == 403
    failed = await client.post(start, headers=_ORIGIN, json={**credentials, "password": "wrong"})
    assert failed.status_code == 401 and "set-cookie" not in failed.headers

    response = await client.post(start, headers=_ORIGIN, json=credentials)
    assert response.status_code == 202
    challenge_cookie = response.headers["set-cookie"]
    assert challenge_cookie.startswith("__Host-finops-otp=")
    assert all(flag in challenge_cookie for flag in ("Secure", "HttpOnly", "SameSite=strict", "Max-Age=180"))
    assert (await client.get(f"{_ROOT}/session")).status_code == 401
    assert (await client.get("/wallets/totals", headers=_ORIGIN)).status_code == 401
    assert (await client.post(confirm, json={"code": otp.now()})).status_code == 403
    with monkeypatch.context() as expired:
        expired.setattr(native_login, "_OTP_TTL", -1)
        assert (await client.post(confirm, headers=_ORIGIN, json={"code": otp.now()})).status_code == 409

    now = int(time.time()) // 30
    valid_codes = {otp.generate_otp(step) for step in range(now - 1, now + 3)}
    wrong_code = next(f"{i:06d}" for i in range(5) if f"{i:06d}" not in valid_codes)
    assert (await client.post(confirm, headers=_ORIGIN, json={"code": wrong_code})).status_code == 401
    assert (await client.get(f"{_ROOT}/session")).status_code == 401
    response = await client.post(confirm, headers=_ORIGIN, json={"code": otp.now()})
    assert response.status_code == 204
    assert any(cookie.startswith("__Host-finops-session=") and "Max-Age=604800" in cookie
               for cookie in response.headers.get_list("set-cookie"))
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": user_id}
    replay = {**_ORIGIN, "Cookie": challenge_cookie.split(";", 1)[0]}
    assert (await client.post(confirm, headers=replay, json={"code": otp.now()})).status_code == 409

    with get_connection() as conn:
        assert conn.execute(
            "SELECT expires_at-issued_at = interval '7 days' FROM public.native_auth_sessions WHERE user_id = %s",
            (user_id,),
        ).fetchone() == (True,)
        conn.execute(
            """
            UPDATE public.native_auth_sessions
            SET issued_at=now()-interval '6 days', expires_at=now()+interval '1 day'
            WHERE user_id=%s
            """,
            (user_id,),
        )
    assert (await client.get(f"{_ROOT}/session")).status_code == 200
    assert (await client.get("/admin/session-check", headers=_ORIGIN)).json()["recent_mfa"] is False
    with get_connection() as conn:
        conn.execute("UPDATE public.native_auth_sessions SET expires_at=now() WHERE user_id=%s", (user_id,))
    assert (await client.get(f"{_ROOT}/session")).status_code == 401


@pytest.mark.anyio
async def test_browser_remembers_totp_through_logout_without_refreshing_grant(client, login_data, monkeypatch):
    user_id, otp = login_data
    start, confirm, logout = (f"{_ROOT}/{route}" for route in ("login/start", "login/totp", "logout"))
    credentials = {"email": _EMAIL, "password": _PASSWORD}
    remember_cookie = "__Host-finops-remember"
    confirmed_at = int(time.time())
    monkeypatch.setattr(native_login, "time", lambda: confirmed_at)

    assert (await client.post(start, headers=_ORIGIN, json=credentials)).status_code == 202
    reply = await client.post(confirm, headers=_ORIGIN, json={"code": otp.now(), "remember": True})
    assert reply.status_code == 204
    ticket = reply.cookies.get(remember_cookie)
    assert ticket
    assert any(cookie.startswith(remember_cookie) and "Max-Age=604800" in cookie
               and all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=strict"))
               for cookie in reply.headers.get_list("set-cookie"))
    assert (await client.get("/admin/session-check", headers=_ORIGIN)).json()["recent_mfa"] is True

    assert (await client.post(logout, headers=_ORIGIN)).status_code == 204
    assert client.cookies.get(remember_cookie) == ticket
    assert (await client.get(f"{_ROOT}/session")).status_code == 401
    assert (await client.post(start, headers=_ORIGIN, json={**credentials, "password": "wrong"})).status_code == 401

    monkeypatch.setattr(native_login, "time", lambda: confirmed_at + 6 * 86400)
    reply = await client.post(start, headers=_ORIGIN, json=credentials)
    assert reply.status_code == 204
    assert reply.cookies.get(remember_cookie) is None
    assert reply.cookies.get("__Host-finops-session").startswith("r.")
    assert "Max-Age=86400" in reply.headers.get_list("set-cookie")[0]
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": user_id}
    assert (await client.get("/admin/session-check", headers=_ORIGIN)).json()["recent_mfa"] is False
    assert (await client.post(logout, headers=_ORIGIN)).status_code == 204

    monkeypatch.setattr(native_login, "time", lambda: confirmed_at + 7 * 86400)
    assert (await client.post(start, headers=_ORIGIN, json=credentials)).status_code == 202
    assert (await client.get(f"{_ROOT}/session")).status_code == 401
    assert (await client.post(f"{logout}?forget_browser=true", headers=_ORIGIN)).status_code == 204
    assert client.cookies.get(remember_cookie) is None

    monkeypatch.setattr(native_login, "time", lambda: confirmed_at)
    client.cookies.set(remember_cookie, ticket)
    with get_connection() as conn:
        conn.execute("UPDATE public.native_auth_credentials SET password_hash = %s WHERE user_id = %s",
                     (hash_password(_PASSWORD), user_id))
    assert (await client.post(start, headers=_ORIGIN, json=credentials)).status_code == 202


@pytest.mark.anyio
async def test_wrong_password_does_not_consume_code_and_lockout_recovers(client, login_data):
    user_id, otp = login_data
    url = f"{_ROOT}/login"
    data = {"email": _EMAIL, "password": "other password", "code": otp.now()}
    for _ in range(5):
        response = await client.post(url, headers=_ORIGIN, json=data)
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid sign-in"}
    data.update(password=_PASSWORD, code=otp.now())
    assert (await client.post(url, headers=_ORIGIN, json=data)).status_code == 401

    with get_connection() as conn:
        conn.execute(
            "UPDATE public.native_auth_credentials SET password_window_until = now() WHERE user_id = %s",
            (user_id,),
        )
    data["code"] = otp.now()
    assert (await client.post(url, headers=_ORIGIN, json=data)).status_code == 204
    with get_connection() as conn:
        assert conn.execute(
            "SELECT password_attempts FROM public.native_auth_credentials WHERE user_id = %s",
            (user_id,),
        ).fetchone() == (0,)


@pytest.mark.anyio
async def test_login_disabled_by_default(client, monkeypatch):
    monkeypatch.delenv("FINOPS_NATIVE_LOGIN", raising=False)
    response = await client.post(f"{_ROOT}/login", headers=_ORIGIN, json={})
    assert response.status_code == 404


@pytest.mark.anyio
async def test_password_only_mode_is_explicit_and_sessions_stop_on_rollback(client, login_data, monkeypatch):
    user_id, _ = login_data
    url = f"{_ROOT}/login"
    data = {"email": _EMAIL, "password": _PASSWORD}
    assert (await client.get(f"{_ROOT}/policy")).json() == {"code_required": True}
    assert (await client.post(url, headers=_ORIGIN, json=data)).status_code == 401

    monkeypatch.setenv("FINOPS_NATIVE_PASSWORD_ONLY", "enabled")
    assert (await client.get(f"{_ROOT}/policy")).json() == {"code_required": False}
    assert (await client.post(url, headers=_ORIGIN, json={**data, "password": "invalid"})).status_code == 401
    assert (await client.post(url, headers=_ORIGIN, json=data)).status_code == 204
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": user_id}

    monkeypatch.delenv("FINOPS_NATIVE_PASSWORD_ONLY")
    assert (await client.get(f"{_ROOT}/session")).status_code == 401
    assert (await client.get("/wallets/totals", headers=_ORIGIN)).status_code == 401


@pytest.mark.anyio
async def test_native_owner_needs_role_pin_fresh_session_and_origin(
    client, login_data, users, monkeypatch, tmp_path,
):
    from hashlib import sha256
    from app import administration as admin

    user_id, totp = login_data
    monkeypatch.setenv("FINOPS_NATIVE_PASSWORD_ONLY", "enabled")
    monkeypatch.setenv("FINOPS_ADMIN_PASSWORD_ONLY", "enabled")
    pin = tmp_path / "finops-owner.sha256"
    monkeypatch.setattr(admin, "OWNER_PIN", pin)
    sub = users[0]["sub"]
    pin.write_text(admin.pair_code(sub, users[0]["telegram_id"]))
    login = await client.post(f"{_ROOT}/login", headers=_ORIGIN,
                              json={"email": _EMAIL, "password": _PASSWORD})
    assert login.status_code == 204
    url = "/admin/summary"
    assert (await client.get(url, headers=_ORIGIN)).status_code == 403
    binding = tmp_path / "native-owner.sha256"
    binding.write_text(sha256(f"finops-role-owner-v1|{user_id}|{sub}".encode()).hexdigest())
    assert (await client.get(url, headers={"Origin": "https://wrong.invalid"})).status_code == 403
    assert (await client.get(url, headers=_ORIGIN)).status_code == 200
    assert (await client.get("/admin/session-check", headers=_ORIGIN)).json()["owner"] is True
    assert (await client.get("/admin/audit", headers=_ORIGIN)).status_code == 200
    pin.write_text("invalid")
    assert (await client.get(url, headers=_ORIGIN)).status_code == 403
    pin.write_text(admin.pair_code(sub, users[0]["telegram_id"]))
    monkeypatch.delenv("FINOPS_ADMIN_PASSWORD_ONLY")
    assert (await client.get(url, headers=_ORIGIN)).status_code == 403
    monkeypatch.delenv("FINOPS_NATIVE_PASSWORD_ONLY")
    assert (await client.get(url, headers=_ORIGIN)).status_code == 401
    credentials = {"email": _EMAIL, "password": _PASSWORD}
    assert (await client.post(f"{_ROOT}/login", headers=_ORIGIN, json=credentials)).status_code == 401
    login = await client.post(f"{_ROOT}/login", headers=_ORIGIN,
                              json={**credentials, "code": totp.now()})
    assert login.status_code == 204
    assert (await client.get(url, headers=_ORIGIN)).status_code == 200
    status = (await client.get("/admin/session-check", headers=_ORIGIN)).json()
    assert status["owner"] and status["recent_mfa"]
    with get_connection() as conn:
        conn.execute("UPDATE native_auth_sessions SET issued_at=now()-interval '6 minutes' WHERE user_id=%s",
                     (user_id,))
    assert (await client.get(url, headers=_ORIGIN)).status_code == 403
    assert (await client.post(f"{_ROOT}/logout", headers=_ORIGIN)).status_code == 204
    assert (await client.get(url, headers=_ORIGIN)).status_code == 401


@pytest.mark.anyio
async def test_telegram_login_matches_linked_id_and_never_grants_local_reauthentication(
    client, login_data, monkeypatch, issue_token, users,
):
    from urllib.parse import parse_qs, urlsplit

    from app import auth, native_telegram

    user_id, _ = login_data
    monkeypatch.setenv("FINOPS_NATIVE_PASSWORD_ONLY", "enabled")
    monkeypatch.setenv("FINOPS_ADMIN_PASSWORD_ONLY", "enabled")
    monkeypatch.setenv("FINOPS_TELEGRAM_LOGIN", "enabled")
    monkeypatch.setenv("FINOPS_TELEGRAM_CLIENT_ID", "123")
    monkeypatch.setenv("FINOPS_TELEGRAM_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setattr(native_telegram, "_JWKS", auth.jwks_client)

    def signed_token(account):
        return issue_token(
            "different-from-telegram-id", id=account, aud="123",
            iss=native_telegram.ISSUER, iat=int(time.time()),
        )

    exchanges = []

    def exchange(code, verifier, client_id):
        exchanges.append(code)
        assert verifier and client_id == "123"
        account = {"no-web-credential": 20202, "first-visit": 30303, "registration-closed": 40404}.get(code, 10101)
        return signed_token(str(account) if code == "first-visit" else account)

    monkeypatch.setattr(native_telegram, "_exchange", exchange)

    async def start():
        response = await client.get(f"{_ROOT}/telegram")
        assert response.status_code == 307
        target = urlsplit(response.headers["location"])
        assert target.hostname == "oauth.telegram.org"
        query = parse_qs(target.query)
        assert query["code_challenge_method"] == ["S256"]
        return query["state"][0]

    await start()
    rejected = await client.get(f"{_ROOT}/telegram/callback", params={"state": "wrong", "code": "fake"})
    assert rejected.headers["location"].endswith("/?telegram=failed")
    assert not exchanges

    state = await start()
    without_email = await client.get(f"{_ROOT}/telegram/callback", params={"state": state, "code": "no-web-credential"})
    assert without_email.headers["location"] == _ORIGIN["Origin"] + "/"
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": users[1]["id"]}
    assert (await client.get("/me/preferences", headers=_ORIGIN)).status_code == 200

    for _ in range(2):
        state = await start()
        created = await client.get(f"{_ROOT}/telegram/callback", params={"state": state, "code": "first-visit"})
        assert created.headers["location"] == _ORIGIN["Origin"] + "/"
    with get_connection() as conn:
        profile = conn.execute("SELECT id FROM public.users WHERE telegram_id = 30303").fetchall()
        assert len(profile) == 1
        conn.execute("UPDATE public.profile_controls SET registration = false")

    try:
        assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": profile[0][0]}
        url = "/me/preferences"
        preferences = (await client.get(url, headers=_ORIGIN)).json()
        assert preferences["contact_email"] is None
        preferences["contact_email"] = "contact@example.test"
        saved = await client.put(url, headers=_ORIGIN, json=preferences)
        assert saved.status_code == 200 and saved.json()["contact_email"] == "contact@example.test"
        assert (await client.post(f"{_ROOT}/login", headers=_ORIGIN,
                                  json={"email": "contact@example.test", "password": _PASSWORD})).status_code == 401
        preferences = saved.json()
        preferences["contact_email"] = None
        cleared = await client.put(url, headers=_ORIGIN, json=preferences)
        assert cleared.status_code == 200 and cleared.json()["contact_email"] is None

        state = await start()
        closed = await client.get(f"{_ROOT}/telegram/callback", params={"state": state, "code": "registration-closed"})
        assert closed.headers["location"].endswith("/?telegram=failed")
    finally:
        with get_connection() as conn:
            conn.execute("UPDATE public.profile_controls SET registration = true")
            conn.execute("DELETE FROM public.users WHERE telegram_id = 30303")

    state = await start()
    logged_in = await client.get(f"{_ROOT}/telegram/callback", params={"state": state, "code": "matched"})
    assert logged_in.headers["location"] == _ORIGIN["Origin"] + "/"
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": user_id}
    status = await client.get("/admin/session-check")
    assert status.status_code == 200 and not status.json()["recent_password"]
    assert not status.json()["recent_mfa"]
    monkeypatch.delenv("FINOPS_NATIVE_PASSWORD_ONLY")
    monkeypatch.delenv("FINOPS_ADMIN_PASSWORD_ONLY")
    assert (await client.get(f"{_ROOT}/policy")).json() == {
        "code_required": True, "telegram_enabled": True,
    }
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": user_id}

    state = await start()
    logged_in = await client.get(f"{_ROOT}/telegram/callback", params={"state": state, "code": "matched"})
    assert logged_in.headers["location"] == _ORIGIN["Origin"] + "/"
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": user_id}
    status = await client.get("/admin/session-check")
    assert status.status_code == 200 and not status.json()["recent_mfa"]
    assert (await client.get("/admin/summary", headers=_ORIGIN)).status_code == 403
    monkeypatch.setenv("FINOPS_TELEGRAM_LOGIN", "disabled")
    assert (await client.get(f"{_ROOT}/policy")).json() == {"code_required": True}
    assert (await client.get(f"{_ROOT}/session")).status_code == 401
    assert (await client.get(f"{_ROOT}/telegram")).status_code == 404


@pytest.mark.anyio
async def test_owner_only_totp_preserves_binding_and_regular_password_limits(
    client, login_data, users, monkeypatch, tmp_path,
):
    from hashlib import sha256
    from app import native_sessions

    owner_id, otp = login_data
    monkeypatch.setenv("FINOPS_NATIVE_OWNER_MFA_ONLY", "enabled")
    monkeypatch.setattr(native_sessions, "OWNER_PIN", tmp_path / "finops-owner.sha256")
    binding = tmp_path / "native-owner.sha256"
    owner_subject = users[0]["sub"]
    regular_id = users[1]["id"]
    regular = {"email": "regular@example.test", "password": _PASSWORD}
    start = f"{_ROOT}/login/start"
    confirm = f"{_ROOT}/login/totp"
    logout = f"{_ROOT}/logout"
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO public.native_auth_credentials (user_id, email_normalized, email_verified_at, password_hash)
            VALUES (%s, %s, now(), %s)
            """,
            (regular_id, regular["email"], hash_password(_PASSWORD)),
        )
    # A missing binding cannot silently give an account password-only access.
    assert (await client.post(start, json=regular, headers=_ORIGIN)).status_code == 401
    binding.write_text(sha256(f"finops-role-owner-v1|{owner_id}|{owner_subject}".encode()).hexdigest())

    for _ in range(5):
        rejected = await client.post(start, json={**regular, "password": "wrong"}, headers=_ORIGIN)
        assert rejected.status_code == 401
    assert (await client.post(start, json=regular, headers=_ORIGIN)).status_code == 401
    with get_connection() as conn:
        conn.execute("UPDATE public.native_auth_credentials SET password_window_until = now() WHERE user_id = %s",
                     (regular_id,))

    reply = await client.post(start, json=regular, headers=_ORIGIN)
    assert reply.status_code == 204
    assert reply.cookies.get("__Host-finops-session").startswith("n.")
    assert (await client.get(f"{_ROOT}/session")).json() == {"user_id": regular_id}
    assert (await client.get("/admin/summary", headers=_ORIGIN)).status_code == 403
    assert (await client.get("/admin/session-check", headers=_ORIGIN)).json()["recent_mfa"] is False
    assert (await client.post(logout, headers=_ORIGIN)).status_code == 204

    owner = {"email": _EMAIL, "password": _PASSWORD}
    assert (await client.post(f"{_ROOT}/login", json=owner, headers=_ORIGIN)).status_code == 401
    assert (await client.post(start, json=owner, headers=_ORIGIN)).status_code == 202
    reply = await client.post(confirm, json={"code": otp.now()}, headers=_ORIGIN)
    assert reply.status_code == 204
    assert reply.cookies.get("__Host-finops-remember")
    assert (await client.post(logout, headers=_ORIGIN)).status_code == 204
    assert (await client.post(start, json=owner, headers=_ORIGIN)).status_code == 204
    assert (await client.post(logout, headers=_ORIGIN)).status_code == 204
    assert (await client.post(start, json=regular, headers=_ORIGIN)).status_code == 204

    # Role promotion or loss of the binding ends the password-only session.
    binding.unlink()
    assert (await client.get(f"{_ROOT}/session")).status_code == 401


@pytest.mark.anyio
async def test_bot_password_recovery(client, login_data, users, issue_token, monkeypatch):
    from app import auth
    from app.native_sessions import issue_session
    from datetime import timedelta

    monkeypatch.setenv("FINOPS_TELEGRAM_RECOVERY", "enabled")
    user_id, _ = login_data
    telegram_id = users[0]["telegram_id"]
    bot_token = issue_token(
        azp=auth.BOT_CLIENT_ID,
        resource_access={auth.KEYCLOAK_AUDIENCE: {"roles": ["telegram-bot"]}},
    )
    bot_headers = {"Authorization": f"Bearer {bot_token}", "X-Telegram-User-ID": str(telegram_id)}
    bot_path = "/bot/password-recovery"
    web_path = f"{_ROOT}/password-recovery"
    assert (await client.post(bot_path, headers={"X-Telegram-User-ID": str(telegram_id)})).status_code == 401
    unknown = await client.post(bot_path, headers={**bot_headers, "X-Telegram-User-ID": str(users[1]["telegram_id"])})
    assert unknown.json() == {"token": None}

    issued = await client.post(bot_path, headers=bot_headers)
    assert issued.status_code == 200 and "no-store" in issued.headers["cache-control"]
    body = {"token": issued.json()["token"], "password": "a new strong FinOps password"}
    assert (await client.post(web_path, json=body)).status_code == 403
    with monkeypatch.context() as expired:
        expired.setattr(native_login, "_RECOVERY_TTL", -1)
        assert (await client.post(web_path, headers=_ORIGIN, json=body)).status_code == 409

    with get_connection() as conn:
        old_session = issue_session(conn, user_id, timedelta(hours=1))
        assert old_session
        factor = conn.execute("SELECT encrypted_secret, last_counter FROM native_auth_totp WHERE user_id = %s",
                              (user_id,)).fetchone()
        conn.execute("UPDATE users SET telegram_id = %s WHERE id = %s", (telegram_id + 1, user_id))
    assert (await client.post(web_path, headers=_ORIGIN, json=body)).status_code == 409
    with get_connection() as conn:
        conn.execute("UPDATE users SET telegram_id = %s WHERE id = %s", (telegram_id, user_id))

    result = await client.post(web_path, headers=_ORIGIN, json=body)
    assert result.status_code == 204
    assert (await client.post(web_path, headers=_ORIGIN, json=body)).status_code == 409
    assert (await client.get(f"{_ROOT}/session", headers={"Cookie": f"{native_login.SESSION_COOKIE}={old_session}"})).status_code == 401
    with get_connection() as conn:
        current_factor = conn.execute(
            "SELECT encrypted_secret, last_counter FROM native_auth_totp WHERE user_id = %s", (user_id,)
        ).fetchone()
        assert current_factor == factor
        current_password = conn.execute(
            "SELECT password_hash FROM native_auth_credentials WHERE user_id = %s", (user_id,)
        ).fetchone()[0]
        assert native_login.verify_password(body["password"], current_password)
        assert not native_login.verify_password(_PASSWORD, current_password)
