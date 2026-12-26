from uuid import uuid4

import pytest

from app import personal
from app.auth import BOT_CLIENT_ID
from app.database import get_connection

pytestmark = pytest.mark.anyio
URL = "/me/ledger.json"


async def test_access(client, users, issue_token):
    assert (await client.get(URL)).status_code == 401
    for token in (issue_token(), issue_token(users[0]["sub"], azp=BOT_CLIENT_ID)):
        assert (await client.get(URL, headers={"Authorization": "Bearer " + token})).status_code == 403
    a = {"Authorization": "Bearer " + issue_token(users[0]["sub"])}
    assert (await client.get(URL + "?user_id=2", headers=a)).status_code == 422
    assert (await client.get("/bot" + URL, headers=a)).status_code == 404


async def test_snapshot_is_private_and_exact(client, users, issue_token):
    headers = [{"Authorization": "Bearer " + issue_token(u["sub"])} for u in users]
    for i, h in enumerate(headers):
        ids = []
        for label in ("Карта", "Запас"):
            r = await client.post("/wallets", headers={**h, "Idempotency-Key": str(uuid4())},
                                  json=dict(name=label + str(i), kind="cash", currency="RUB"))
            ids.append(r.json()["id"])
        r = await client.post("/transfers", headers={**h, "Idempotency-Key": str(uuid4())},
                              json=dict(from_wallet=ids[0], to_wallet=ids[1], amount="0.10"))
        assert r.status_code == 200
        cat = (await client.post("/categories", headers=h, json=dict(type="expense", name="Food"+str(i)))).json()
        with get_connection() as db:
            db.execute("""INSERT INTO transactions(user_id,category_id,amount,description)
                          SELECT %s,%s,123.45,%s FROM generate_series(1,105)""",
                       (users[i]["id"], cat["id"], 'Чек "1"\n' + str(i)))
    for i, h in enumerate(headers):
        response = await client.get(URL, headers=h)
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        assert "attachment" in response.headers["content-disposition"]
        data = response.json()
        assert data["format"] == "finops-ledger-v1"
        assert [x["name"] for x in data["categories"]] == ["Food"+str(i)]
        assert [x["name"] for x in data["wallets"]] == ["Карта"+str(i), "Запас"+str(i)]
        assert len(data["transfers"]) == 1 and data["transfers"][0]["amount"] == "0.1000"
        assert len(data["transactions"]) == 105
        assert all(t["description"] == 'Чек "1"\n' + str(i) and t["amount"] == "123.45"
                   and t["currency"] is None for t in data["transactions"])
        assert all(k not in response.text for k in ("user_id", "request_id", "telegram_id", "keycloak_sub"))


async def test_limit_no_partial_download(client, users, issue_token, monkeypatch):
    h = {"Authorization": "Bearer " + issue_token(users[0]["sub"])}
    with personal._slots:
        assert (await client.get(URL, headers=h)).status_code == 429
    monkeypatch.setattr(personal, "MAX_BYTES", 30)
    r = await client.get(URL, headers=h)
    assert r.status_code == 413 and "content-disposition" not in r.headers
    monkeypatch.setattr(personal, "MAX_BYTES", 4096)
    assert (await client.get(URL, headers=h)).json()["transactions"] == []


async def test_profile_cache_and_record_cap(client, users, issue_token, monkeypatch):
    h = {"Authorization": "Bearer " + issue_token(users[0]["sub"])}
    me = await client.get("/auth/me", headers=h)
    assert me.headers["cache-control"] == "private, no-store"
    assert me.json()["telegram_id"] == users[0]["telegram_id"]
    for name in ("One","Two"):
        r = await client.post("/categories", headers=h, json=dict(type="income",name=name))
        assert r.status_code == 200
    monkeypatch.setattr(personal, "MAX_ROWS", 1)
    assert (await client.get(URL, headers=h)).status_code == 413
    monkeypatch.setattr(personal, "MAX_ROWS", 2)
    assert len((await client.get(URL, headers=h)).json()["categories"]) == 2
