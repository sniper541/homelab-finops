import time
import pytest
from app import administration as admin
from app.database import get_connection


@pytest.mark.anyio
async def test_controls(client, users, issue_token, monkeypatch, tmp_path):
    a, b = users
    pin = tmp_path / "approved"
    pin.write_text(admin.pair_code(a["sub"], a["telegram_id"]))
    monkeypatch.setattr(admin, "OWNER_PIN", pin)
    def headers(user, sid="session", age=0):
        token = issue_token(user["sub"], sid=sid, auth_time=int(time.time())-age, acr="2",
                            amr=["pwd","otp"], resource_access={"finops-api":{"roles":["finops-owner"]}})
        return {"Authorization": "Bearer " + token}
    owner, other = headers(a), headers(b)
    bot = {"Authorization":"Bearer "+issue_token(azp="finops-bot", resource_access={
        "finops-api":{"roles":["telegram-bot"]}}), "X-Telegram-User-ID":"20202"}
    url = "/admin/controls"
    async def apply(action, target=None, message="", who=owner, expected=200):
        version = (await client.get(url, headers=who)).json()["version"]
        data = dict(version=version, action=action, target=target, message=message)
        response = await client.post(url, headers=who, json=data)
        assert response.status_code == expected
        if expected != 200:
            return
        data.update(response.json())
        assert (await client.post(url, headers=headers(a,"another"), json=data)).status_code==409
        assert (await client.post(url, headers=who, json=data)).json()=={"applied":True}
        assert (await client.post(url, headers=who, json=data)).status_code==409
    for h in (headers(a,age=305),other,bot):
        assert (await client.get(url, headers=h)).status_code==403
    assert (await client.get(url, headers=owner)).json()["backup"] is None
    await apply("block",a["id"],expected=403)
    await apply("support",b["id"])
    assert (await client.get(url,headers=other)).json()["profiles"]==[]
    await apply("admin",b["id"],who=other,expected=403)
    await apply("admin",b["id"])
    profiles=(await client.get(url,headers=other)).json()["profiles"]
    assert profiles[0]["role"]=="owner"
    assert set(profiles[0])=={"id","role","active","self","linked"}
    await apply("block",a["id"],who=other,expected=403)
    await apply("close",who=other,expected=403)
    await apply("user",b["id"])
    assert (await client.get(url, headers=other)).status_code==403
    await apply("block",b["id"])
    for status, action in [(403,"unblock"),(200,None)]:
        assert (await client.get("/auth/me",headers=other)).status_code==status
        assert (await client.get("/bot/categories",headers=bot)).status_code==status
        if action:
            await apply(action,b["id"])
    await apply("close")
    reg="/bot/users/register"
    assert (await client.post(reg,headers=bot,json={})).status_code==200
    bot["X-Telegram-User-ID"]="30303"
    assert (await client.post(reg,headers=bot,json={})).status_code==403
    await apply("open")
    assert (await client.post(reg,headers=bot,json={})).status_code==200
    await apply("publish",message="test")
    assert (await client.get("/announcement",headers=other)).json()=={"message":"test"}
    await apply("withdraw")
    assert (await client.get("/announcement",headers=other)).json()=={"message":""}
    with get_connection() as db:
        assert db.execute("SELECT count(*) FROM audit_events WHERE action='controls.block'").fetchone()[0]==1
