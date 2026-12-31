from decimal import Decimal
from uuid import uuid4

import pytest
import psycopg
from app.database import get_connection


@pytest.mark.anyio
async def test_wallet_and_transfer_contract(client,users,issue_token):
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]

    async def create(headers,name,currency="RUB"):
        payload = dict(name=name,kind="cash",currency=currency,opening_balance="10.30")
        h = {**headers,"Idempotency-Key":str(uuid4())}
        result = await client.post("/wallets",headers=h,json=payload)
        assert result.status_code==200, result.text
        assert (await client.post("/wallets",headers=h,json=payload)).json()==result.json()
        return result.json()["id"]

    src,dst = await create(a,"cash"),await create(a,"card")
    foreign = await create(b,"cash")
    usd = await create(a,"bank","USD")
    assert [w["id"] for w in (await client.get("/wallets",headers=b)).json()]==[foreign]
    h = {**a,"Idempotency-Key":str(uuid4())}
    async def move(target,amount="0.10"):
        return await client.post("/transfers",headers=h,json=dict(from_wallet=src,to_wallet=target,amount=amount))
    assert (await move(foreign)).status_code==404
    assert (await move(usd)).status_code==422
    assert (await move(src)).status_code==422
    assert (await move(dst,"1.999")).status_code==422
    result = await move(dst)
    assert result.status_code==200, result.text
    assert (await move(dst)).json()==result.json()
    assert (await move(dst,"3.00")).status_code==409
    balances = [Decimal(r["balance"]) for r in (await client.get("/wallets",headers=a)).json()]
    assert balances==[Decimal("10.20"),Decimal("10.40"),Decimal("10.30")]
    assert (await client.get("/reports/summary",headers=a)).json()==dict(income=0,expense=0,balance=0)
    edit=dict(name="Savings",version=1,icon="piggy-bank",color="#123456",archived=True)
    assert (await client.put(f"/wallets/{src}",headers=b,json=edit)).status_code==404
    assert (await client.put(f"/wallets/{src}",headers=a,json=edit)).status_code==200
    assert (await client.put(f"/wallets/{src}",headers=a,json=edit)).status_code==409
    assert (await client.get("/wallets?archived=true",headers=a)).json()[0]["id"]==src
    h["Idempotency-Key"]=str(uuid4())
    assert (await move(dst)).status_code==404
    assert (await client.get("/wallets")).status_code==401
    assert (await client.get("/wallets?user_id=1",headers=a)).status_code==422


def test_rls_unprivileged_role(users):
    a,b = [u["id"] for u in users]
    with get_connection() as db:
        db.execute("CREATE ROLE isolated_ledger_reader NOLOGIN")
        db.execute("GRANT SELECT, INSERT ON wallets TO isolated_ledger_reader")
        for owner in (a,b):
            db.execute("INSERT INTO wallets(user_id,name,kind,currency) VALUES (%s,'test','card','RUB')",(owner,))
        db.execute("SET LOCAL ROLE isolated_ledger_reader")
        assert db.execute("SELECT count(*) FROM wallets").fetchone()[0]==0
        db.execute("SELECT set_config('finops.user_id',%s,true)",(str(a),))
        assert db.execute("SELECT user_id FROM wallets").fetchall()==[(a,)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
            db.execute("INSERT INTO wallets(user_id,name,kind,currency) VALUES (%s,'other','cash','RUB')",(b,))
        db.rollback()


@pytest.mark.anyio
async def test_bot_web_share_wallet(client, users, issue_token):
    a = {"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    service = issue_token(azp="finops-bot", resource_access={"finops-api":{"roles":["telegram-bot"]}})
    bot = {"Authorization":"Bearer "+service,"X-Telegram-User-ID":str(users[0]["telegram_id"]),
           "Idempotency-Key":str(uuid4())}
    result = await client.post("/bot/wallets",headers=bot,json=dict(name="cash",currency="RUB",kind="cash"))
    assert result.status_code==200
    assert (await client.get("/wallets",headers=a)).json()[0]["id"]==result.json()["id"]
    assert (await client.get("/bot/wallets",headers=a)).status_code==403
    assert (await client.get("/wallets",headers=bot)).status_code==403


@pytest.mark.anyio
async def test_delete_unused_wallet_only(client, users, issue_token):
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]

    async def create(name, opening="0"):
        res = await client.post("/wallets", headers={**a, "Idempotency-Key":str(uuid4())},
                                json=dict(name=name,kind="cash",currency="RUB",opening_balance=opening))
        assert res.status_code == 200
        return res.json()["id"]

    empty = await create("empty")
    funded = await create("funded", "1")
    used = await create("used")
    assert (await client.post("/transfers", headers={**a,"Idempotency-Key":str(uuid4())},
                              json=dict(from_wallet=used,to_wallet=funded,amount="1"))).status_code == 200
    assert (await client.delete(f"/wallets/{empty}?version=1", headers=b)).status_code == 404
    assert (await client.delete(f"/wallets/{empty}?version=2", headers=a)).status_code == 409
    for wallet in (funded, used):
        res = await client.delete(f"/wallets/{wallet}?version=1", headers=a)
        assert res.status_code == 409 and res.json()["detail"] == "Wallet is in use"
    assert (await client.delete(f"/wallets/{empty}?version=1", headers=a)).json() == {"deleted": True}
    assert [r["id"] for r in (await client.get("/wallets", headers=a)).json()] == [funded, used]
