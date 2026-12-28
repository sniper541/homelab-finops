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
