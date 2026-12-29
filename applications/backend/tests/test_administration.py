import time
import pytest
from uuid import uuid4
from app import administration as admin
from app.database import get_connection


@pytest.mark.anyio
async def test_owner_summary(client,users,issue_token,tmp_path,monkeypatch):
    pin = tmp_path/"approved"
    monkeypatch.setattr(admin,"OWNER_PIN",pin)
    now = int(time.time())
    def session(index=0,role="finops-owner",**overrides):
        claims = dict(resource_access={"finops-api":{"roles":[role]}},acr="2",amr=["pwd","otp"],auth_time=now)
        claims.update(overrides)
        return {"Authorization":"Bearer "+issue_token(users[index]["sub"],**claims)}
    url="/admin/summary"
    assert (await client.get(url)).status_code==401
    owner=session()
    assert (await client.get(url,headers=owner)).status_code==403
    pair=await client.get("/admin/pair",headers=session(role="user"))
    assert pair.status_code==200 and "no-store" in pair.headers["cache-control"]
    assert set(pair.json())=={"code"}
    assert (await client.get("/admin/pair",headers=session(azp="finops-bot"))).status_code==403
    pin.write_text(pair.json()["code"])
    for headers in [session(1),session(role="user"),session(role="finops-support"),session(role="finops-admin"),
                    session(azp="finops-bot"),session(azp="other"),session(acr="1"),session(amr=["pwd"]),
                    session(auth_time=now-310),session(auth_time=now+100),session(auth_time=True),
                    session(amr="otp pwd"),session(act={}),session(resource_access={}),
                    session(resource_access={"finops-api":{"roles":"finops-owner"}})]:
        assert (await client.get(url,headers=headers)).status_code==403
    assert (await client.get(url+"?user_id=1",headers=owner)).status_code==422
    result=await client.get(url,headers=owner)
    assert result.status_code==200 and "no-store" in result.headers["cache-control"]
    assert set(result.json())=={"users","enabled","transactions","new_7d","dau","wau","mau","registrations_utc"}
    assert result.json()["users"]>=2
    assert result.json()["dau"] >= 1
    assert result.json()["mau"] >= result.json()["wau"] >= result.json()["dau"]
    with get_connection() as db:
        db.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                      VALUES (%s,'test.audit',%s,'allowed'),(%s,'test.audit',%s,'allowed')""",
                   (users[0]["id"],uuid4(),users[0]["id"],uuid4()))
    audit = await client.get("/admin/audit?limit=1", headers=owner)
    assert audit.status_code == 200 and "no-store" in audit.headers["cache-control"]
    assert set(audit.json()) == {"items", "limit", "before_id", "next_before_id", "has_more"}
    assert audit.json()["limit"] == 1 and len(audit.json()["items"]) == 1
    assert audit.json()["has_more"] is True and audit.json()["next_before_id"] is not None
    event = audit.json()["items"][0]
    assert set(event) == {"event_id", "actor_id", "action", "occurred_at", "result"}
    assert event["action"] == "test.audit" and event["actor_id"] == users[0]["id"]
    assert "request_id" not in audit.text
    next_page = await client.get(f"/admin/audit?limit=1&before_id={audit.json()['next_before_id']}", headers=owner)
    assert next_page.status_code == 200 and next_page.json()["items"][0]["event_id"] < event["event_id"]
    assert next_page.json()["items"][0]["action"] == "test.audit"
    assert (await client.get("/admin/audit?limit=101", headers=owner)).status_code == 422
    assert (await client.get("/admin/audit?before_id=0", headers=owner)).status_code == 422
    assert (await client.get("/admin/audit", headers=session(role="finops-admin"))).status_code == 403
    with get_connection() as db:
        assert db.execute("""SELECT count(*) FROM audit_events WHERE actor_id=%s AND action='admin.summary'
                             AND result='allowed'""",(users[0]["id"],)).fetchone()[0]==1
    with monkeypatch.context() as mode:
        mode.setenv("FINOPS_ADMIN_PASSWORD_ONLY", "enabled")
        fresh_password = session(acr="1", amr=["pwd"])
        assert (await client.get("/admin/session-check", headers=fresh_password)).json() == {
            "recent_mfa": False, "code_required": False, "recent_password": True,
        }
        assert (await client.get(url, headers=fresh_password)).status_code == 200
        for headers in (
            session(role="user", acr="1", amr=["pwd"]),
            session(acr="1", amr=["pwd"], auth_time=now-310),
            session(acr="1", amr=["otp"]),
            session(acr="1", amr=["pwd"], act={}),
        ):
            assert (await client.get(url, headers=headers)).status_code == 403
    assert (await client.get(url, headers=fresh_password)).status_code == 403
    with get_connection() as db:
        db.execute("UPDATE users SET telegram_id=NULL WHERE id=%s",(users[0]["id"],))
    assert (await client.get(url,headers=owner)).status_code==403
    assert (await client.get("/admin/pair",headers=owner)).status_code==403



@pytest.mark.anyio
async def test_owner_status_is_bounded_and_fails_unknown(client,users,issue_token,tmp_path,monkeypatch):
    pin=tmp_path/"approved"
    monkeypatch.setattr(admin,"OWNER_PIN",pin)
    now=int(time.time())
    def session(role="finops-owner",**overrides):
        claims=dict(resource_access={"finops-api":{"roles":[role]}},acr="2",amr=["pwd","otp"],auth_time=now)
        claims.update(overrides)
        return {"Authorization":"Bearer "+issue_token(users[0]["sub"],**claims)}
    pair=await client.get("/admin/pair",headers=session(role="user"))
    pin.write_text(pair.json()["code"])
    assert (await client.get("/admin/status")).status_code==401
    assert (await client.get("/admin/status",headers=session(role="finops-admin"))).status_code==403

    def metrics(query):
        if "deployment=\"finops-api\"" in query:
            return 2
        if "deployment=\"finops-bot\"" in query:
            return 1
        if query=="min(pg_up)":
            return 1
        if "finops_http_requests_total" in query:
            return 3
        if "finops_bot_authenticated_api_requests_total" in query:
            assert "or vector" not in query
            return 7.03
        return None
    monkeypatch.setattr(admin,"prometheus_value",metrics)
    result=await client.get("/admin/status",headers=session())
    assert result.status_code==200 and "no-store" in result.headers["cache-control"]
    assert result.json()=={"monitoring":"available","api":"healthy","telegram_bot":"healthy",
                           "telegram_bot_requests_5m":7,"postgresql":"healthy","api_5xx_5m":3}
    with get_connection() as db:
        assert db.execute("SELECT count(*) FROM audit_events WHERE actor_id=%s AND action='admin.status' AND result='allowed'",
                          (users[0]["id"],)).fetchone()[0]==1

    for sample in (None, 0, float("nan")):
        monkeypatch.setattr(admin,"prometheus_value",
                            lambda q: sample if "finops_bot_authenticated" in q else metrics(q))
        data=(await client.get("/admin/status",headers=session())).json()
        assert data["telegram_bot_requests_5m"] == (0 if sample == 0 else None)
        assert data["monitoring"] == ("available" if sample == 0 else "partial")

    monkeypatch.setattr(admin,"prometheus_value",lambda query:None)
    partial=await client.get("/admin/status",headers=session())
    assert partial.status_code==200
    assert partial.json()=={"monitoring":"partial","api":"unknown","telegram_bot":"unknown",
                            "telegram_bot_requests_5m":None,"postgresql":"unknown","api_5xx_5m":None}


@pytest.mark.anyio
async def test_activity_is_web_only_and_throttled(client,users,issue_token):
    def headers(azp="finops-web"):
        return {"Authorization":"Bearer "+issue_token(users[0]["sub"],azp=azp)}
    with get_connection() as db:
        db.execute("UPDATE users SET last_activity_at=NULL WHERE id=%s",(users[0]["id"],))
    assert (await client.get("/admin/pair",headers=headers())).status_code==200
    with get_connection() as db:
        recent=db.execute("SELECT last_activity_at FROM users WHERE id=%s",(users[0]["id"],)).fetchone()[0]
        assert recent is not None
        db.execute("UPDATE users SET last_activity_at=now()-interval '1 minute' WHERE id=%s",(users[0]["id"],))
        before=db.execute("SELECT last_activity_at FROM users WHERE id=%s",(users[0]["id"],)).fetchone()[0]
    assert (await client.get("/admin/pair",headers=headers())).status_code==200
    with get_connection() as db:
        after=db.execute("SELECT last_activity_at FROM users WHERE id=%s",(users[0]["id"],)).fetchone()[0]
        db.execute("UPDATE users SET last_activity_at=NULL WHERE id=%s",(users[0]["id"],))
    assert after==before
    assert (await client.get("/admin/pair",headers=headers("finops-bot"))).status_code==403
    with get_connection() as db:
        assert db.execute("SELECT last_activity_at FROM users WHERE id=%s",(users[0]["id"],)).fetchone()[0] is None


@pytest.mark.anyio
async def test_mfa_preflight_grants_no_access(client,users,issue_token):
    url="/admin/session-check"
    assert (await client.get(url)).status_code==401
    now=int(time.time())
    def session(**overrides):
        claims=dict(auth_time=now,acr="2",amr=["pwd","otp"])
        claims.update(overrides)
        return {"Authorization":"Bearer "+issue_token(users[0]["sub"],**claims)}
    for change in (dict(azp="finops-bot"),dict(act={}),dict(azp="other")):
        assert (await client.get(url,headers=session(**change))).status_code==403
    for change in (dict(amr=None),dict(amr=["otp"]),dict(amr=["pwd"]),dict(acr="1"),
                   dict(auth_time=now-301),dict(auth_time=now+120),dict(auth_time=None)):
        assert (await client.get(url,headers=session(**change))).json()=={"recent_mfa":False}
    result=await client.get(url,headers=session())
    assert result.json()=={"recent_mfa":True} and "no-store" in result.headers["cache-control"]
    assert (await client.get("/admin/summary",headers=session())).status_code==403
    assert (await client.get("/admin/audit",headers=session())).status_code==403
