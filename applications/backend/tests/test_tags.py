from uuid import uuid4

import pytest

from app.database import get_connection
from app.ledger import scoped

pytestmark = pytest.mark.anyio


async def test_tag_filters_and_replacement(client,users,issue_token):
    a,b=[{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    async def create(headers,label):
        h={**headers,"Idempotency-Key":str(uuid4())}
        wid=(await client.post("/wallets",headers=h,json={"kind":"cash","name":"Cash","currency":"RUB"})).json()["id"]
        payload=dict(amount="3.21",wallet_id=wid,type="expense",new_category="Food",
                     occurred_at="2026-03-01T04:36:00Z",tags=["Travel"," Ремонт "])
        result=await client.post("/entries",headers=h,json=payload)
        assert result.status_code==200
        assert (await client.post("/entries",headers=h,json=payload)).json()==result.json()
        return dict(payload,version=1,category_id=(await client.get("/categories",headers=headers)).json()[0]["id"],
                    new_category=None),result.json()["id"]
    payload,row=await create(a,"a")
    _,other=await create(b,"b")
    async def search(h,**params):
        res=await client.post("/transactions/search",headers=h,json=params)
        assert res.status_code==200
        return res.json()
    assert [r["id"] for r in await search(a,tag="travel")]==[row]
    assert [r["id"] for r in await search(b,search="ремон")]==[other]
    assert not await search(a,tag="Trav")
    saved=(await client.get("/me/ledger.json",headers=a)).json()["transactions"][0]
    assert set(saved["tags"])=={"Travel","Ремонт"}
    async def change(h,**fields):
        return await client.put(f"/entries/{row}",headers={**h,"Idempotency-Key":str(uuid4())},
                                json={**payload,**fields})
    for bad in [[""],["a,b"],["a\x00"],["a","A"],["x"*65],[str(i) for i in range(13)]]:
        assert (await change(a,tags=bad)).status_code==422
    assert (await change(b,tags=[])).status_code==404
    assert (await change(a,tags=[])).status_code==200
    assert not await search(a,tag="Travel")
    assert (await search(a))[0]["tags"]==[]
    assert (await search(a))[0]["amount_text"]=="3.21"
    assert (await search(b,tag="Travel"))[0]["id"]==other


async def test_role(users):
    with get_connection() as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='finops_runtime'").fetchone():
            pytest.skip("Optional runtime role")
        assert not db.execute("SELECT has_table_privilege('finops_runtime','tags','DELETE')").fetchone()[0]
        db.execute("SET LOCAL ROLE finops_runtime")
        with scoped(db, users[0]["id"]) as cur:
            cur.execute("INSERT INTO tags(user_id,name) VALUES (%s,'test') RETURNING id",(users[0]["id"],))
            assert cur.fetchone()["id"]
        with scoped(db, users[1]["id"]) as cur:
            assert not cur.execute("SELECT id FROM tags").fetchall()


async def test_old_receipt_and_sort(client,users,issue_token):
    from app.main import Entry
    from hashlib import sha256
    h={"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    def key():
        return {**h,"Idempotency-Key":str(uuid4())}
    wid=(await client.post("/wallets",headers=key(),json={"kind":"cash","name":"Cash","currency":"RUB"})).json()["id"]
    payload=dict(amount="3.21",wallet_id=wid,type="expense",new_category="Food",
                 occurred_at="2026-03-01T04:36:00Z")
    first=key()
    res=await client.post("/entries",headers=first,json=payload)
    assert res.status_code==200
    with get_connection() as db:
        old=sha256(Entry(**payload).model_dump_json(exclude={"tags"}).encode()).digest()
        assert db.execute("SELECT payload_digest FROM request_receipts WHERE request_id=%s",
                          (first["Idempotency-Key"],)).fetchone()[0]==old
    other=dict(payload,amount="2.00",new_category="Cafe",occurred_at="2026-03-02T03:00:00Z")
    assert (await client.post("/entries",headers=key(),json=other)).status_code==200
    for order,expected in [("largest","3.21"),("smallest","2.00"),("oldest","3.21"),("recent","2.00")]:
        result=await client.post("/transactions/search",headers=h,json={"order":order})
        assert result.json()[0]["amount_text"]==expected
