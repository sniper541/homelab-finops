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
    assert report["timezone"]=="America/New_York"
    assert report["start"]==report["end"]=="2024-03-10"
    assert [(r["currency"],r["count"],r["net"]) for r in report["totals"]]==[
        ("RUB",1,"123456789012.37"),("USD",1,"123456789012.37"),(None,2,"0.22")]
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
