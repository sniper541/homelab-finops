import uuid

import jwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app import auth
from app.database import get_connection


def verify(value):
    return auth.verify_access_token(HTTPAuthorizationCredentials(scheme="Bearer",credentials=value))


def test_correct_signed_token(issue_token):
    sub=str(uuid.uuid4())
    assert verify(issue_token(sub))["sub"] == sub


@pytest.mark.parametrize("claims", [{"iss":"https://wrong.invalid"},{"exp":1},{"aud":"another-api"},
    {"sub":"not-a-uuid"},{"sub":""},{"aud":None},{"iss":None},{"exp":None}])
def test_invalid_claims(issue_token,claims):
    with pytest.raises(HTTPException) as error:
        verify(issue_token(**claims))
    assert error.value.status_code == 401


@pytest.mark.parametrize("value", ["malformed", "a.b.c", ""])
def test_malformed_token(issue_token,value):
    with pytest.raises(HTTPException) as error:
        verify(value)
    assert error.value.status_code == 401


def test_signature_and_algorithm(issue_token):
    value=issue_token()
    head,payload,signature=value.split('.')
    altered=('a' if signature[0]!='a' else 'b')+signature[1:]
    for token in [f'{head}.{payload}.{altered}',jwt.encode({'sub':str(uuid.uuid4())},None,algorithm='none',headers={'kid':'test-only'})]:
        with pytest.raises(HTTPException) as error:
            verify(token)
        assert error.value.status_code == 401


def test_audience_list(issue_token):
    assert verify(issue_token(aud=['account','finops-api']))


@pytest.mark.anyio
async def test_linked_unknown_inactive(client,users,issue_token):
    headers={'Authorization':'Bearer '+issue_token(users[0]['sub'])}
    response=await client.get('/auth/me',headers=headers)
    assert response.status_code == 200 and response.json()['id'] == users[0]['id']
    assert (await client.get('/auth/me',headers={'Authorization':'Bearer '+issue_token()})).status_code == 403
    with get_connection() as conn:
        conn.execute('UPDATE users SET is_active=false WHERE id=%s',(users[0]['id'],))
    assert (await client.get('/auth/me',headers=headers)).status_code == 403


def test_realm_role_authorization():
    payload={'realm_access':{'roles':['user','admin']}}
    user={'id':123}
    assert auth.require_roles('admin')(payload,user) is user
    with pytest.raises(HTTPException): auth.require_roles('admin')({'realm_access':{'roles':['user']}})
    assert auth.realm_roles({'realm_access':{'roles':'admin'}}) == frozenset()


def test_bot_authentication_counter_ignores_invalid_service_identity():
    before=auth.BOT_API_REQUESTS._value.get()
    payload={"azp":auth.BOT_CLIENT_ID,"resource_access":{auth.KEYCLOAK_AUDIENCE:{"roles":["telegram-bot"]}}}
    assert auth.require_legacy_bot(payload) is payload
    assert auth.BOT_API_REQUESTS._value.get()==before+1
    with pytest.raises(HTTPException):
        auth.require_legacy_bot({"azp":auth.BOT_CLIENT_ID,"resource_access":{}})
    assert auth.BOT_API_REQUESTS._value.get()==before+1


@pytest.mark.anyio
async def test_profile_operations_with_restricted_runtime_grants(client, users, issue_token, monkeypatch):
    from contextlib import contextmanager
    from app import main

    with get_connection() as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='finops_runtime'").fetchone():
            pytest.skip("Optional runtime role")
        db.execute("GRANT SELECT ON users TO finops_runtime")
        db.execute("GRANT INSERT ON user_settings TO finops_runtime")
        db.execute("GRANT SELECT ON user_settings TO finops_runtime")
        db.execute("GRANT USAGE ON SEQUENCE users_id_seq TO finops_runtime")
        db.execute("SET LOCAL ROLE finops_runtime")
        for privilege in ("DELETE", "UPDATE", "INSERT"):
            assert not db.execute("SELECT has_table_privilege(current_user,'public.users',%s)",
                                  (privilege,)).fetchone()[0]
        assert not db.execute("SELECT has_column_privilege(current_user,'public.users','id','UPDATE')").fetchone()[0]

    @contextmanager
    def runtime_connection():
        with get_connection() as db:
            db.execute("SET LOCAL ROLE finops_runtime")
            yield db

    monkeypatch.setattr(auth, "get_connection", runtime_connection)
    monkeypatch.setattr(main, "get_connection", runtime_connection)
    web = {"Authorization": "Bearer " + issue_token(users[0]["sub"])}
    assert (await client.get("/auth/me", headers=web)).status_code == 200
    token = issue_token(azp=auth.BOT_CLIENT_ID,
                        resource_access={auth.KEYCLOAK_AUDIENCE: {"roles": ["telegram-bot"]}})
    bot = {"Authorization": "Bearer " + token, "X-Telegram-User-ID": "30303"}
    first = await client.post("/bot/users/register", headers=bot, json={"first_name": "Synthetic"})
    assert first.status_code == 200
    replay = await client.post("/bot/users/register", headers=bot, json={})
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]


def test_native_browser_session_checks_origin_and_never_replaces_bearer(monkeypatch):
    from contextlib import nullcontext

    from fastapi import Request

    monkeypatch.setenv("FINOPS_NATIVE_LOGIN", "enabled")
    monkeypatch.setenv("FINOPS_NATIVE_WEB_ORIGIN", "https://app.example.test")
    monkeypatch.setattr(auth, "get_connection", lambda: nullcontext(object()))
    monkeypatch.setattr(auth, "session_identity", lambda conn, token: (42, 123) if token == "valid" else None)

    def request(method="GET", origin=None, bearer=None, token="valid"):
        headers = [(b"cookie", f"{auth.SESSION_COOKIE}={token}".encode())]
        if origin:
            headers.append((b"origin", origin.encode()))
        if bearer:
            headers.append((b"authorization", bearer.encode()))
        return Request({"type": "http", "method": method, "headers": headers})

    identity = auth.verify_browser_access(request(), None)
    assert identity["azp"] == "finops-web" and identity["native_user_id"] == 42
    assert identity["auth_time"] == 123 and identity["amr"] == ["pwd", "otp"]
    assert len(identity["sid"]) == 64 and "valid" not in identity["sid"]
    assert auth.verify_browser_access(request("POST", "https://app.example.test"), None)["native_user_id"] == 42
    for incoming, code in (
        (request("POST"), 403),
        (request("POST", "https://wrong.example.test"), 403),
        (request(token="revoked"), 401),
        (request(bearer="Basic unexpected"), 401),
    ):
        with pytest.raises(HTTPException) as error:
            auth.verify_browser_access(incoming, None)
        assert error.value.status_code == code

    monkeypatch.delenv("FINOPS_NATIVE_LOGIN")
    with pytest.raises(HTTPException) as error:
        auth.verify_browser_access(request(), None)
    assert error.value.status_code == 401
