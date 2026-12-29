import asyncio
from uuid import uuid4

import pytest

from app.database import get_connection
from app.ledger import scoped

pytestmark=pytest.mark.anyio


def key(h):
    return {**h,"Idempotency-Key":str(uuid4())}


@pytest.mark.parametrize("limited,currency", [(False, "RUB"), (True, "USD")])
async def test_plans(client,users,issue_token,monkeypatch,limited,currency):
    if limited:
        from contextlib import contextmanager
        from app import planning
        with get_connection() as db:
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='finops_runtime'").fetchone():
                pytest.skip("Optional runtime role")
            db.execute("GRANT SELECT,INSERT,UPDATE ON transactions,categories,user_settings TO finops_runtime")
            db.execute("GRANT USAGE ON SEQUENCE transactions_id_seq TO finops_runtime")
        @contextmanager
        def runtime():
            with get_connection() as db:
                db.execute("SET LOCAL ROLE finops_runtime")
                yield db
        monkeypatch.setattr(planning,"get_connection",runtime)
    events=[]
    monkeypatch.setattr("app.planning.publish_transaction_created",events.append,raising=False)
    a,b=[{"Authorization":"Bearer "+issue_token(u["sub"])} for u in users]
    wallet=(await client.post("/wallets",headers=key(a),json=dict(name="One",kind="cash",currency=currency,opening_balance="50.50"))).json()["id"]
    cat=(await client.post("/categories",headers=a,json=dict(name="Rent",type="expense"))).json()["id"]
    goal=dict(name="Trip",wallet_id=wallet,target="100.00")
    h=key(a)
    for _ in range(2):
        assert (await client.post("/plans/goals",headers=h,json=goal)).status_code==200
    assert (await client.post("/plans/goals",headers=key(b),json=goal)).status_code==404
    async def plans(headers):
        return (await client.get("/plans?month=2024-01-01",headers=headers)).json()
    budget=dict(month="2024-01-01",amount="10.00",category_id=cat)
    if currency != "RUB":
        budget["currency"] = currency
    assert (await client.post("/plans/budgets",headers=key(b),json=budget)).status_code==404
    assert (await client.post("/plans/budgets",headers=key(a),json=budget)).status_code==200
    assert (await client.post("/plans/budgets",headers=key(a),json=budget)).status_code==409
    assert (await client.post("/plans/budgets",headers=key(a),json=dict(budget,category_id=None))).status_code==200
    rule=dict(wallet_id=wallet,category_id=cat,amount="10.01",cadence="month",first_due="2024-01-31")
    assert (await client.post("/plans/rules",headers=key(b),json=rule)).status_code==404
    assert (await client.post("/plans/rules",headers=key(a),json=rule)).status_code==200
    start=await plans(a)
    assert start["goals"][0]["balance"]=="50.50"
    assert not events and (await plans(b))["rules"]==[]
    due=start["rules"][0]
    assert due["due"] and due["next_due"]=="2024-01-31"
    path=f"/plans/rules/{due['id']}/confirm"
    body=dict(due=due["next_due"],confirm=True)
    async def confirm(headers):
        return await client.post(path,headers=headers,json=body)
    assert (await confirm(key(b))).status_code==404
    h=key(a)
    results=await asyncio.gather(confirm(h),confirm(h))
    assert all(r.status_code==200 for r in results)
    assert (await confirm(key(a))).status_code==409
    assert len(events)==1
    end=await plans(a)
    assert end["rules"][0]["next_due"]=="2024-02-29"
    assert end["goals"][0]["balance"]=="40.49"
    assert [r["state"] for r in end["budgets"]]==["over","over"]
    assert end["budgets"][0]["spent"]=="10.01"
    assert end["budgets"][0]["currency"] == end["goals"][0]["currency"] == end["rules"][0]["currency"] == currency
    if currency != "RUB":
        rub_budget = dict(budget, currency="RUB")
        assert (await client.post("/plans/budgets",headers=key(a),json=rub_budget)).status_code==200
        other, = [b for b in (await plans(a))["budgets"] if b["currency"] == "RUB"]
        assert other["spent"] == "0.00"
    new={**budget,"amount":"11.00","version":1}
    r=await client.post("/plans/budgets",headers=key(a),json=new)
    assert r.status_code==200
    assert (await client.post("/plans/budgets",headers=key(a),json=new)).status_code==409
    assert "near" in [r["state"] for r in (await plans(a))["budgets"] if r["currency"] == currency]
    entry=results[0].json()["id"]
    assert (await client.post(f"/transactions/{entry}/trash?version=1",headers=a)).status_code==200
    assert all(b["spent"] == "0.00" for b in (await plans(a))["budgets"])
    body["due"]="2024-02-29"
    assert (await confirm(key(a))).status_code==200
    assert (await plans(a))["rules"][0]["next_due"]=="2024-03-31"
    g=end["goals"][0]
    assert (await client.post(f"/plans/goals/{g['id']}/archive?version=1",headers=a)).status_code==200
    assert not (await plans(a))["goals"]
    assert (await client.post(f"/plans/rules/{due['id']}/pause",headers=a)).status_code==200
    assert not (await plans(a))["rules"]
    assert (await client.get("/plans?month=2025-01-05",headers=a)).status_code==422
    assert (await client.get("/plans")).status_code==401
    assert (await client.get("/plans?user_id=1",headers=b)).status_code==422


async def test_permissions(users):
    with get_connection() as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='finops_runtime'").fetchone():
            pytest.skip("Optional runtime role")
        db.execute("SET LOCAL ROLE finops_runtime")
        with scoped(db,users[0]["id"]) as cur:
            cur.execute("INSERT INTO monthly_budgets(user_id,currency,period,amount) VALUES (%s,'RUB','2026-03-01',10)",(users[0]["id"],))
            for table in ("monthly_budgets","savings_goals","recurring_rules"):
                assert not cur.execute("SELECT has_table_privilege('finops_runtime',%s,'DELETE') AS allowed",(table,)).fetchone()["allowed"]
        with scoped(db,users[1]["id"]) as cur:
            assert cur.execute("SELECT * FROM monthly_budgets").fetchall()==[]
