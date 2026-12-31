from decimal import Decimal
from uuid import uuid4

import pytest

pytestmark = pytest.mark.anyio


async def test_entry(client, users, issue_token):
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
    for changes in [dict(user_id=1), dict(source="bot"), dict(amount="0.001"), dict(amount="0"),
                    dict(occurred_at="2025-03-01T12:00"), dict(new_category=" "), dict(category_id=1)]:
        assert (await post(h, **changes)).status_code == 422
    result = await post(h)
    assert result.status_code == 200
    assert (await post(h)).json() == result.json()
    assert (await post(h, amount="10.16")).status_code == 409
    assert (await post(key(a))).status_code == 409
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
    history_before_archive = (await client.get("/transactions", headers=a)).json()
    report_path = "/reports/period?period=all&details=true"
    report = await client.get(report_path, headers=a)
    assert report.is_success and report.json()["totals"]
    assert (await client.delete("/categories/"+str(category["category_id"]), headers=a)).is_success
    assert (await client.get("/transactions", headers=a)).json() == history_before_archive
    assert (await client.get(report_path, headers=a)).json() == report.json()
    service = issue_token(azp="finops-bot", resource_access={"finops-api": {"roles": ["telegram-bot"]}})
    bot = {"Authorization": "Bearer " + service, "X-Telegram-User-ID": str(users[0]["telegram_id"])}
    for path, headers in (("/categories", a), ("/bot/categories", bot)):
        active = await client.get(path + "?type=expense", headers=headers)
        assert active.is_success and active.json() == []
    archived = (await client.get("/categories?archived=true", headers=a)).json()
    assert [row["id"] for row in archived] == [category["category_id"]]
    assert (await post(key(a), **category)).status_code == 404
    edit = dict(name="Old", version=1, icon="card", color="#123456", archived=True)
    assert (await client.put(f"/wallets/{wid}", headers=a, json=edit)).is_success
    assert (await post(key(a), new_category="New")).status_code == 404
    assert (await post(h)).json() == result.json()
    assert len((await client.get("/transactions", headers=a)).json()) == 3


async def test_bot_expense_batch_is_atomic_and_idempotent(client, users, issue_token):
    owner = {"Authorization": "Bearer " + issue_token(users[0]["sub"])}
    service = issue_token(azp="finops-bot", resource_access={"finops-api": {"roles": ["telegram-bot"]}})
    bot = {"Authorization": "Bearer " + service, "X-Telegram-User-ID": str(users[0]["telegram_id"]),
           "Idempotency-Key": str(uuid4())}
    wallet = await client.post("/wallets", headers={**owner, "Idempotency-Key": str(uuid4())},
                               json=dict(name="Cash", kind="cash", currency="RUB"))
    assert wallet.is_success
    assert (await client.post("/bot/categories/defaults", headers=bot)).is_success
    categories = (await client.get("/bot/categories?type=expense", headers=bot)).json()
    item = dict(type="expense", wallet_id=wallet.json()["id"], category_id=categories[0]["id"],
                amount="1000", occurred_at="2025-03-01T01:00:00+03:00")
    second = {**item, "category_id": categories[1]["id"], "amount": "200"}

    async def post(*rows, headers=bot):
        return await client.post("/bot/entries/batch", headers=headers, json={"entries": rows})

    assert (await post(item, second, headers=owner)).status_code in (401, 403)
    assert (await post(item, {**second, "category_id": 2**63 - 1})).status_code == 404
    assert (await client.get("/transactions", headers=owner)).json() == []
    result = await post(item, second)
    assert result.status_code == 200 and result.json() == {"count": 2}
    assert (await post(item, second)).json() == result.json()
    assert (await post(item, {**second, "amount": "201"})).status_code == 409
    rows = (await client.get("/transactions", headers=owner)).json()
    assert len(rows) == 2
    assert {(row["category"]["id"], Decimal(row["amount_text"])) for row in rows} == {
        (item["category_id"], Decimal("1000")), (second["category_id"], Decimal("200")),
    }
    assert all(row["source"] == "telegram" and row["occurred_at"].startswith("2025-02-28T22:00") for row in rows)
