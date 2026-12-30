import asyncio
from uuid import uuid4

import pytest

from app.database import get_connection

pytestmark = pytest.mark.anyio


async def test_preferences(client, users, issue_token):
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    path="/me/preferences"
    current=await client.get(path,headers=a)
    assert current.status_code==200 and "no-store" in current.headers["cache-control"]
    pref=current.json()
    assert pref==dict(display_name=None,timezone="Europe/Moscow",version=None,base_currency="RUB",contact_email=None)
    body=dict(pref,display_name="  Имя ",timezone="Asia/Tokyo",base_currency="USD")
    for patch in (dict(user_id=1),dict(timezone="Bad/Zone"),dict(display_name="bad\x00")):
        assert (await client.put(path,headers=a,json={**body,**patch})).status_code==422
    results=await asyncio.gather(*(client.put(path,headers=a,json=body) for _ in range(2)))
    assert sorted(r.status_code for r in results)==[200,409]
    saved=(await client.get(path,headers=a)).json()
    assert saved["display_name"]=="Имя" and saved["version"]
    assert (await client.get(path,headers=b)).json()==pref
    assert (await client.get("/reports/period?period=day",headers=a)).json()["timezone"]=="Asia/Tokyo"
    legacy_body = {k:v for k,v in saved.items() if k != "base_currency"}
    updated = (await client.put(path, headers=a, json=dict(legacy_body, display_name=""))).json()
    assert updated["display_name"] is None and updated["base_currency"] == "USD"
    assert (await client.put(path,headers=a,json=saved)).status_code==409


async def test_deletion_request(client, users, issue_token):
    a,b=[{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    path="/me/deletion-request"
    key=str(uuid4())
    body={"confirm":True}
    async def send(k):
        return await client.post(path,headers={**a,"Idempotency-Key":k},json=body)
    assert (await client.get(path,headers=a)).json()=={"pending":False}
    assert (await client.post(path,headers={**a,"Idempotency-Key":key},json={"confirm":False})).status_code==422
    result=await send(key)
    assert result.status_code==200 and result.json()["request_id"]==key
    assert (await send(key)).json()==result.json()
    assert (await send(str(uuid4()))).status_code==409
    assert (await client.get(path,headers=b)).json()=={"pending":False}
    cancel={"request_id":key}
    assert (await client.post(path+"/cancel",headers=b,json=cancel)).status_code==404
    assert (await client.post(path+"/cancel",headers=a,json=cancel)).json()=={"pending":False}
    assert (await send(key)).status_code==409
    assert (await client.get(path,headers=a)).json()=={"pending":False}
    with get_connection() as db:
        assert db.execute("SELECT count(*) FROM users WHERE is_active").fetchone()[0]==2
        assert db.execute("SELECT count(*) FROM audit_events WHERE request_id=%s",(key,)).fetchone()[0]==2
    for route in [path,"/me/preferences"]:
        assert (await client.get(route)).status_code==401
        assert (await client.get(route,headers={"Authorization":"Bearer "+issue_token(users[0]["sub"],azp="finops-bot")})).status_code==403


async def test_bot_timezone(client, users, issue_token):
    web = {"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    service = issue_token(azp="finops-bot", resource_access={"finops-api":{"roles":["telegram-bot"]}})
    bot = {"Authorization":"Bearer "+service,"X-Telegram-User-ID":"10101"}
    path = "/bot/timezone"
    assert (await client.get(path,headers=web)).status_code==403
    initial=(await client.get(path,headers=bot)).json()
    assert initial=={"timezone":"Europe/Moscow","version":None}
    assert (await client.put(path,headers=bot,json=dict(initial,display_name="bad"))).status_code==422
    assert (await client.put(path,headers=bot,json=dict(initial,timezone="Bad/Zone"))).status_code==422
    assert (await client.put("/me/preferences",headers=web,json=dict(initial,display_name="Demo"))).status_code==200
    assert (await client.put(path,headers=bot,json=initial)).status_code==409
    updated=(await client.get(path,headers=bot)).json()
    assert set(updated)=={"timezone","version"}
    res=await client.put(path,headers=bot,json=dict(updated,timezone="Asia/Tokyo"))
    assert res.status_code==200 and set(res.json())=={"timezone","version"}
    assert (await client.get("/me/preferences",headers=web)).json()["display_name"]=="Demo"
    assert (await client.get(path,headers={**bot,"X-Telegram-User-ID":"20202"})).json()==initial
