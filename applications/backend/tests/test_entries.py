from decimal import Decimal
from uuid import uuid4

import pytest

pytestmark = pytest.mark.anyio


async def test_entry(client, users, issue_token, monkeypatch):
    events = []
    monkeypatch.setattr("app.main.publish_transaction_created", events.append)
    a, b = [{"Authorization": "Bearer " + issue_token(u["sub"])} for u in users]

    def key(h):
        return {**h, "Idempotency-Key": str(uuid4())}

    async def wallet(h, currency="RUB"):
        body = dict(name=currency, kind="card", currency=currency)
        return (await client.post("/wallets", headers=key(h), json=body)).json()["id"]

    async def balance():
        return Decimal((await client.get("/wallets", headers=a)).json()[0]["balance"])

    wid = await wallet(a)
    h = key(a)
    data = dict(wallet_id=wid, type="expense", new_category="Food", amount="10.15",
                occurred_at="2025-03-01T01:00:00+03:00", description="Tea")

    async def post(headers, **changes):
        return await client.post("/entries", headers=headers, json={**data, **changes})

    assert (await post({})).status_code == 401
    assert (await post(a)).status_code == 422
    assert (await post(h, wallet_id=await wallet(b))).status_code == 404
    assert (await post(h, wallet_id=await wallet(a, "USD"))).status_code == 422
    for changes in [dict(user_id=1), dict(source="bot"), dict(amount="0.001"), dict(amount="0"),
                    dict(occurred_at="2025-03-01T12:00"), dict(new_category=" "), dict(category_id=1)]:
        assert (await post(h, **changes)).status_code == 422
    result = await post(h)
    assert result.status_code == 200
    assert (await post(h)).json() == result.json()
    assert (await post(h, amount="10.16")).status_code == 409
    assert (await post(key(a))).status_code == 409
    assert len(events) == 1
    assert await balance() == Decimal("-10.15")
    t, = (await client.get("/transactions", headers=a)).json()
    assert t["wallet_id"] == wid and t["currency"] == "RUB" and t["source"] == "web"
    assert t["occurred_at"].startswith("2025-02-28T22:00")
    category = dict(new_category=None, category_id=t["category"]["id"])
    assert (await post(key(a), **category, type="income")).status_code == 404
    assert (await post(key(b), wallet_id=(await client.get("/wallets", headers=b)).json()[0]["id"],
                       **category)).status_code == 404
    assert (await post(key(a), **category)).status_code == 200
    assert (await post(key(a), type="income", new_category="Pay", amount="21")).status_code == 200
    assert await balance() == Decimal("0.70")
    path = "/transactions/" + str(t["id"])
    assert (await client.post(path+"/trash?version=1", headers=a)).status_code == 200
    assert await balance() == Decimal("10.85")
    assert (await client.post(path+"/restore?version=2", headers=a)).status_code == 200
    assert await balance() == Decimal("0.70")
    assert (await client.delete("/categories/"+str(category["category_id"]), headers=a)).is_success
    assert (await post(key(a), **category)).status_code == 404
    edit = dict(name="Old", version=1, icon="card", color="#123456", archived=True)
    assert (await client.put(f"/wallets/{wid}", headers=a, json=edit)).is_success
    assert (await post(key(a), new_category="New")).status_code == 404
    assert (await post(h)).json() == result.json()
    assert len(events) == 3
