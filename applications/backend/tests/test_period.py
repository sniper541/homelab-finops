import pytest
from app.database import get_connection

pytestmark = pytest.mark.anyio


async def test_local_report(client, users, issue_token):
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    path="/reports/period?period=day&on=2024-03-10"
    assert (await client.get(path)).status_code==401
    assert (await client.get(path+"&user_id=12",headers=a)).status_code==422
    assert (await client.get("/reports/period?period=invalid",headers=a)).status_code==422
    assert (await client.get("/reports/period?period=week&on=9999-12-31",headers=a)).status_code==422
    uid=users[0]["id"]
    cat=(await client.post("/categories",headers=a,json=dict(name="Work",type="income"))).json()["id"]
    with get_connection() as db:
        db.execute("INSERT INTO user_settings(user_id,timezone) VALUES (%s,'America/New_York')",(uid,))
        for when in ["2024-03-10T04:59:59Z","2024-03-10T05:00:00Z",
                     "2024-03-11T03:59:59Z","2024-03-11T04:00:00Z"]:
            db.execute("INSERT INTO transactions(user_id,category_id,amount,occurred_at) VALUES (%s,%s,0.11,%s)",
                       (uid,cat,when))
        for currency in ["RUB","USD"]:
            wid=db.execute("INSERT INTO wallets(user_id,name,kind,currency) VALUES (%s,%s,'cash',%s) RETURNING id",
                           (uid,currency,currency)).fetchone()[0]
            for deleted in [None,"2024-03-12T10:00:00Z"]:
                db.execute("""INSERT INTO transactions(user_id,category_id,amount,occurred_at,wallet_id,currency,source,deleted_at)
                              VALUES (%s,%s,123456789012.37,'2024-03-10T10:00:00Z',%s,%s,'web',%s)""",
                           (uid,cat,wid,currency,deleted))
    res=await client.get(path,headers=a)
    assert "no-store" in res.headers["cache-control"]
    report=res.json()
    for code,expected in (("USD",1),("legacy",2),("RUB",1),("EUR",0)):
        query=dict(currency=code,category_id=cat,start="2024-03-10",end="2024-03-10")
        results=await client.post("/transactions/search",headers=a,json=query)
        assert results.status_code==200 and len(results.json())==expected
        assert (await client.post("/transactions/search",headers=b,json=query)).json()==[]
    assert report["timezone"]=="America/New_York"
    assert report["start"]==report["end"]=="2024-03-10"
    assert [(r["currency"],r["count"],r["net"]) for r in report["totals"]]==[
        ("RUB",1,"123456789012.37"),("USD",1,"123456789012.37"),(None,2,"0.22")]
    all_time = (await client.get("/reports/period?period=all",headers=a)).json()
    assert [(r["currency"],r["count"]) for r in all_time["totals"]]==[("RUB",1),("USD",1),(None,4)]
    assert (await client.get(path,headers=b)).json()["totals"]==[]
    token=issue_token(azp="finops-bot",resource_access={"finops-api":{"roles":["telegram-bot"]}})
    service={"Authorization":"Bearer "+token,"X-Telegram-User-ID":str(users[0]["telegram_id"])}
    assert (await client.get("/bot"+path,headers=service)).json()==report
    assert (await client.get("/bot"+path,headers=a)).status_code==403
    assert (await client.get(path,headers=service)).status_code==403


@pytest.mark.parametrize("period,start,end", [
    ("week","2024-02-26","2024-03-03"),("month","2024-02-01","2024-02-29"),
    ("year","2024-01-01","2024-12-31")])
async def test_calendar(client, users, issue_token, period, start, end):
    h={"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    row=(await client.get("/reports/period?period="+period+"&on=2024-02-29",headers=h)).json()
    assert (row["start"],row["end"],row["timezone"])==(start,end,"Europe/Moscow")


@pytest.mark.parametrize("params,start,end", [
    ("quarter&on=2024-02-29","2024-01-01","2024-03-31"),
    ("quarter&on=2024-01-01&previous=true","2023-10-01","2023-12-31"),
    ("month&on=2024-03-31&previous=true","2024-02-01","2024-02-29"),
    ("week&on=2024-01-01&previous=true","2023-12-25","2023-12-31"),
    ("day&on=2024-03-01&previous=true","2024-02-29","2024-02-29"),
    ("range&on=2024-02-29&through=2024-03-02","2024-02-29","2024-03-02")])
async def test_previous_periods(client, users, issue_token, params, start, end):
    h={"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    row=(await client.get("/reports/period?period="+params,headers=h)).json()
    assert (row["start"],row["end"])==(start,end)


async def test_invalid_ranges(client, users, issue_token):
    h={"Authorization":"Bearer "+issue_token(users[0]["sub"])}
    for args in ("range","range&on=2024-04-02&through=2024-04-01","day&through=2024-04-02",
                 "range&previous=true&on=2024-01-01&through=2024-02-01"):
        assert (await client.get("/reports/period?period="+args,headers=h)).status_code==422


async def test_insights(client,users,issue_token):
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    uid=users[0]["id"]
    cat=(await client.post("/categories",headers=a,json=dict(name="Food",type="expense"))).json()["id"]
    with get_connection() as db:
        db.execute("""INSERT INTO transactions(user_id,category_id,amount,occurred_at)
                      SELECT %s,%s,1.25,'2024-02-01T10:00:00Z' FROM generate_series(1,120)""",(uid,cat))
        db.execute("""INSERT INTO transactions(user_id,category_id,amount,occurred_at)
                      VALUES (%s,%s,12.40,'2024-01-31T20:59:59Z'),(%s,%s,24,'2024-02-29T20:59:59Z')""",
                   (uid,cat,uid,cat))
    path="/reports/period?details=true&period=month&on=2024-02-17"
    report=(await client.get(path,headers=a)).json()
    row=report["totals"][0]
    assert row["count"]==121 and row["daily"]=="6.00" and row["expense"]=="174.00"
    assert row["largest_expense"]=="24.00" and row["forecast"] is None
    assert row["groups"]==[dict(id=cat,name="Food",amount="174.00",type="expense")]
    assert row["previous"]["expense"]=="12.40" and row["previous"]["change"]=="161.60"
    assert [r["expense"] for r in row["points"]]==["150.00","24.00"]
    assert (await client.get(path,headers=b)).json()["totals"]==[]
    half=(await client.get("/reports/period?period=half&on=2024-09-10&details=true",headers=a)).json()
    assert half["start"]=="2024-07-01" and half["end"]=="2024-12-31"
    assert half["totals"][0]["count"]==0 and half["totals"][0]["previous"]["expense"]=="186.40"
    all_time=(await client.get("/reports/period?period=all&details=true",headers=a)).json()
    assert all_time["totals"][0]["previous"] is None
