from uuid import uuid4

import pytest

pytestmark=pytest.mark.anyio
HEADER="date;type;category;amount;description"
ROW='2025-03-01;expense;Кафе;12,35;"Кофе; чай"'


async def test_csv(client,users,issue_token):
    a,b=[{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    wallet=(await client.post("/wallets",headers={**a,"Idempotency-Key":str(uuid4())},
                              json={"name":"Cash","kind":"cash","currency":"USD"})).json()["id"]
    for kind,name in [("expense","Кафе"),("income","Pay")]:
        await client.post("/categories",headers=a,json=dict(name=name,type=kind))
    data=dict(wallet_id=wallet,csv="\ufeff"+HEADER+"\n"+ROW+"\n2025-03-02;income;Pay;100.00;")
    async def preview(headers,body):
        return await client.post("/imports/csv/preview",headers=headers,json=body)
    async def apply(headers,body,receipt):
        return await client.post("/imports/csv/confirm",headers=headers,json={**body,"receipt":receipt,"confirm":True})
    assert (await preview({},data)).status_code==401
    assert (await preview(b,data)).status_code==404
    for invalid in [ROW+"\n"+ROW, ROW.replace("12,35","-9"), ROW.replace("Кафе","Missing"),
                    ROW.replace("Кофе","=123"), ROW.replace("2025","202X"),"bad;row",ROW.replace("Кофе","\x00")]:
        assert (await preview(a,dict(data,csv=HEADER+"\n"+invalid))).status_code==422
    result=await preview(a,data)
    assert result.status_code==200 and "no-store" in result.headers["cache-control"]
    receipt=result.json()["receipt"]
    assert result.json()["currency"]=="USD"
    assert result.json()["expense"]=="12.35" and result.json()["income"]=="100.00"
    assert (await client.get("/transactions",headers=a)).json()==[]
    assert (await apply(a,dict(data,csv=data["csv"].replace("12,35","15,20")),receipt)).status_code==409
    assert (await apply(b,data,receipt)).status_code in (404,409)
    assert (await apply(a,data,str(uuid4()))).status_code==409
    for _ in range(2):
        r=await apply(a,data,receipt)
        assert r.status_code==200 and r.json()["count"]==2
    rows=(await client.get("/transactions",headers=a)).json()
    assert len(rows)==2 and all(r["source"]=="import" and r["currency"]=="USD" for r in rows)
    assert rows[-1]["description"]=="Кофе; чай"
    assert (await preview(a,data)).status_code==409
    assert (await preview(a,dict(data,csv=HEADER+"\n"+ROW))).status_code==409
    assert (await client.get("/wallets",headers=a)).json()[0]["balance"].startswith("87.65")


async def test_batch_limit_and_expired_receipt(client,users,issue_token):
    from app.database import get_connection
    h={"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    wid=(await client.post("/wallets",headers={**h,"Idempotency-Key":str(uuid4())},
           json=dict(name="Import",kind="cash",currency="RUB"))).json()["id"]
    await client.post("/categories",headers=h,json=dict(name="Кафе",type="expense"))
    path="/imports/csv/"
    data=dict(wallet_id=wid,csv=HEADER+"\n"+"\n".join(f"2026-01-02;expense;Кафе;0.01;test-{n}" for n in range(100)))
    result=await client.post(path+"preview",headers=h,json=data)
    assert result.json()["expense"]=="1.00"
    receipt=result.json()["receipt"]
    assert (await client.post(path+"preview",headers=h,json=dict(data,csv=data["csv"]+"\n"+ROW))).status_code==422
    with get_connection() as db:
        db.execute("UPDATE request_receipts SET created_at=now()-interval '11 minutes' WHERE request_id=%s",(receipt,))
    assert (await client.post(path+"confirm",headers=h,json=dict(data,receipt=receipt,confirm=True))).status_code==409
    assert (await client.get("/transactions",headers=h)).json()==[]
    result=await client.post(path+"preview",headers=h,json=data)
    result=await client.post(path+"confirm",headers=h,json=dict(data,receipt=result.json()["receipt"],confirm=True))
    assert result.json()["count"]==100
    assert (await client.get("/reports/summary",headers=h)).json()["expense"]==1


async def test_moneyok_history(client,users,issue_token):
    from app.database import get_connection

    a,b=[{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    wallet=(await client.post("/wallets",headers={**a,"Idempotency-Key":str(uuid4())},
                              json={"name":"Cash","kind":"cash","currency":"RUB"})).json()["id"]
    header='"Дата"\t"Сумма"\t"Валюта"\t"Счет"\t"Статья"\t"Группа статей"\t"Комментарий"'
    expense='"2021.12.01"\t"-2,50"\t""\t"Cash"\t"Кафе"\t""\t"Чай"'
    income='"2026.12.31"\t"30"\t"RUB"\t"Cash"\t"Работа"\t""\t""'
    empty='""\t""\t""\t""\t""\t""\t""'
    data=dict(wallet_id=wallet,csv="\ufeff"+"\ufeff\r\n".join([header,empty,income,*[expense]*5922]))

    async def preview(headers,body):
        return await client.post("/imports/csv/preview",headers=headers,json=body)

    assert (await preview(b,data)).status_code==404
    wrong=await preview(a,{**data,"csv":data["csv"].replace('"RUB"','"USD"')})
    assert wrong.status_code==422 and wrong.json()["detail"]["reason"]=="currency_mismatch"
    result=await preview(a,data)
    assert result.status_code==200
    view=result.json()
    assert view["count"]==5923 and len(view["rows"])==100 and view["new_categories"]==2
    assert (view["from_date"],view["to_date"])==("2021-12-01","2026-12-31")
    assert view["expense"]=="14805.00" and view["income"]=="30.00"
    assert (await client.get("/categories",headers=a)).json()==[]
    assert (await client.get("/transactions",headers=a)).json()==[]

    approval={**data,"receipt":view["receipt"],"confirm":True}
    result=await client.post("/imports/csv/confirm",headers=a,json=approval)
    assert result.status_code==200 and result.json()=={"count":5923,"replayed":False}
    result=await client.post("/imports/csv/confirm",headers=a,json=approval)
    assert result.status_code==200 and result.json()=={"count":5923,"replayed":True}
    assert (await preview(a,data)).status_code==409
    categories=(await client.get("/categories",headers=a)).json()
    assert {(c["type"],c["name"]) for c in categories}=={("expense","Кафе"),("income","Работа")}
    with get_connection() as db:
        records=db.execute("""SELECT count(*) AS n,min(occurred_at) AS first,max(occurred_at) AS last
                              FROM transactions WHERE user_id=%s AND source='import'""",
                           (users[0]["id"],)).fetchone()
    assert records[0]==5923
    assert records[1].date().isoformat()=="2021-12-01"
    assert records[2].date().isoformat()=="2026-12-31"
