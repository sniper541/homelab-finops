import csv
from io import BytesIO, StringIO
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from app.database import get_connection
from app.report_download import csv_cell


@pytest.mark.parametrize("text", ["=1", " @x", "\t+2", "-3", "\ufeff＝1", "\n＠x"])
def test_csv_text(text):
    assert csv_cell(text).startswith("'")


@pytest.mark.anyio
async def test_report_files(client, users, issue_token):
    a, b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    path = "/reports/export/{}?period=month&on=2024-02-29"
    assert (await client.get(path.format("csv"))).status_code == 401
    assert (await client.get(path.format("pdf"), headers=a)).status_code == 422
    assert (await client.get(path.format("xlsx")+"&user_id=1", headers=a)).status_code == 422
    name = '=1+1;"<&>'
    cat = (await client.post("/categories", headers=a, json=dict(name=name,type="expense"))).json()["id"]
    with get_connection() as db:
        db.execute("""INSERT INTO transactions(user_id,category_id,amount,occurred_at)
                      VALUES (%s,%s,12.34,'2024-02-29T10:00:00Z')""",(users[0]["id"],cat))
    for fmt in ("csv","xlsx"):
        r = await client.get(path.format(fmt),headers=a)
        assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
        assert r.headers["content-disposition"].endswith(fmt+'"')
        other = await client.get(path.format(fmt),headers=b)
        assert other.status_code == 200
        if fmt == "csv":
            data = list(csv.reader(StringIO(r.content.decode("utf-8-sig")),delimiter=";"))
            assert any(row[2:] == ["'"+name,"12,34"] for row in data)
            assert "12,34" not in other.text
        else:
            def sheet(response):
                with ZipFile(BytesIO(response.content)) as z:
                    return ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
            root = sheet(r)
            assert not root.findall(".//{*}f")
            assert name in list(root.itertext()) and "12.34" in list(root.itertext())
            assert name not in list(sheet(other).itertext())


@pytest.mark.anyio
async def test_combined_filters(client, users, issue_token):
    from app.tags import replace_tags
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    path = "/reports/filtered/{}?period=month&on=2024-02-29"
    cat = (await client.post("/categories",headers=a,json=dict(name="Trip",type="expense"))).json()["id"]
    uid = users[0]["id"]
    with get_connection() as db:
        db.execute("SELECT set_config('finops.user_id',%s,true)",(str(uid),))
        wid=db.execute("""INSERT INTO wallets(user_id,name,kind,currency)
                          VALUES (%s,'test','cash','RUB') RETURNING id""",(uid,)).fetchone()[0]
        for date,tag in [("2024-02-14","flight"),("2024-02-16","car"),("2024-01-10","car")]:
            tid=db.execute("""INSERT INTO transactions(user_id,category_id,amount,occurred_at,wallet_id,currency,source)
                              VALUES (%s,%s,23.12,%s,%s,'RUB','web') RETURNING id""",
                           (uid,cat,date,wid)).fetchone()[0]
            replace_tags(db,uid,tid,[tag,"holiday"])
    filters=dict(currency="RUB",kind="expense",category_id=cat,wallet_id=wid,tag=" FLIGHT ")
    url = path.format("json")
    assert (await client.post(url,json=filters)).status_code==401
    assert (await client.post(url,json=dict(user_id=uid),headers=a)).status_code==422
    assert (await client.post(url,json=filters,headers=b)).json()["totals"]==[]
    result=(await client.post(url,json=filters,headers=a)).json()["totals"][0]
    assert result["count"]==1 and result["expense"]=="23.12" and result["previous"]["count"]==0
    for name,value in dict(currency="USD",kind="income",category_id=cat+1,wallet_id=wid+1,tag="missing").items():
        assert (await client.post(url,json={**filters,name:value},headers=a)).json()["totals"]==[]
    csv_file=await client.post(path.format("csv"),json=filters,headers=a)
    assert "23,12" in csv_file.text and "46,24" not in csv_file.text and "FLIGHT" not in csv_file.text


@pytest.mark.anyio
async def test_active_balances_control_ledger(client, users, issue_token):
    from decimal import Decimal
    a,b = [{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    uid = users[0]["id"]
    cat = (await client.post("/categories",headers=a,json=dict(name="Trip",type="expense"))).json()["id"]
    with get_connection() as db:
        db.execute("SELECT set_config('finops.user_id',%s,true)",(str(uid),))
        w1,w2 = [db.execute("""INSERT INTO wallets(user_id,name,kind,currency,opening_balance,created_at)
            VALUES (%s,%s,'cash','RUB',%s,'2023-12-01T10:00Z') RETURNING id""",(uid,name,opening)).fetchone()[0]
            for name,opening in [("A",100),("B",50)]]
        db.execute("""INSERT INTO transfers(user_id,from_wallet,to_wallet,currency,amount,occurred_at,request_id)
            VALUES (%s,%s,%s,'RUB',80,'2024-01-03T10:00Z',gen_random_uuid())""",(uid,w1,w2))
        db.execute("""INSERT INTO transactions(user_id,category_id,amount,occurred_at,wallet_id,currency,source)
            VALUES (%s,%s,40.15,'2024-02-20T10:00Z',%s,'RUB','web')""",(uid,cat,w1))
    path="/reports/filtered/json?period=range&on=2024-01-01&through=2024-02-29"
    result=(await client.post(path,json={},headers=a)).json()
    assert result["totals"][0]["monthly"]=="20.08"
    assert result["totals"][0]["largest"]=="40.15"
    total,=result["balances"]
    assert Decimal(total["opening"])==150
    assert [Decimal(p["value"]) for p in total["points"]]==[150,Decimal("109.85")]
    first,=(await client.post(path,json={"wallet_id":w1},headers=a)).json()["balances"]
    assert Decimal(first["closing"])==Decimal("-20.15")
    assert (await client.post(path,json={},headers=b)).json()["balances"]==[]
    assert (await client.post(path,json={"kind":"expense"},headers=a)).json()["balances"]==[]
