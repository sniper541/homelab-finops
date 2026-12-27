from uuid import uuid4

import pytest

pytestmark = pytest.mark.anyio


async def test_edit_entry(client, users, issue_token, monkeypatch):
    events=[]
    monkeypatch.setattr("app.main.publish_transaction_created",events.append)
    a,b=[{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    def fresh(h):
        return {**h,"Idempotency-Key":str(uuid4())}
    async def wallet(h,name):
        return (await client.post("/wallets",headers=fresh(h),json={"kind":"cash","currency":"RUB","name":name})).json()["id"]
    one,two,foreign=await wallet(a,"One"),await wallet(a,"Two"),await wallet(b,"Private")
    data=dict(wallet_id=one,new_category="Tea",type="expense",description="Test",amount="2.50",
              occurred_at="2025-03-20T08:30:45Z")
    original=(await client.post("/entries",headers=fresh(a),json=data)).json()["id"]
    path=f"/entries/{original}"
    change=dict(data,version=1,wallet_id=two,amount="3.15",new_category="Coffee")
    async def edit(headers, **patch):
        return await client.put(path,headers=headers,json={**change,**patch})
    assert (await edit(fresh(b))).status_code==404
    assert (await edit(fresh(a),wallet_id=foreign)).status_code==404
    assert (await edit(fresh(a),user_id=users[1]["id"])).status_code==422
    h=fresh(a)
    response=await edit(h)
    assert response.status_code==200 and response.json()=={"id":original}
    assert (await edit(h)).json()==response.json()
    assert (await edit(fresh(a))).status_code==409
    assert (await edit(h,amount="9.00")).status_code==409
    assert len(events)==1
    row,=(await client.get("/transactions",headers=a)).json()
    assert row["version"]==2 and row["category"]["name"]=="Coffee"
    assert row["amount_text"]=="3.15" and row["wallet_id"]==two
    copy=dict(data,wallet_id=two,amount="3.15",category_id=row["category"]["id"],new_category=None)
    h=fresh(a)
    for _ in range(2):
        result=await client.post("/entries",headers=h,json=copy)
        assert result.status_code==200 and result.json()["id"]!=original
    assert len(events)==2
    assert [float(w["balance"]) for w in (await client.get("/wallets",headers=a)).json()]==[0,-6.3]
    assert (await client.post(f"/transactions/{original}/trash?version=2",headers=a)).status_code==200
    assert (await edit(fresh(a),version=3)).status_code==409
