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
    assert (await plans(b))["rules"]==[]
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


async def test_subscription_lifecycle(client, users, issue_token):
    from datetime import UTC

    from app import auth

    user = users[0]
    web = {"Authorization": "Bearer " + issue_token(user["sub"])}
    token = issue_token(azp=auth.BOT_CLIENT_ID,
                        resource_access={auth.KEYCLOAK_AUDIENCE: {"roles": ["telegram-bot"]}})
    bot = {"Authorization": "Bearer " + token, "X-Telegram-User-ID": str(user["telegram_id"])}
    wallet = (await client.post("/wallets", headers=key(web), json=dict(
        name="One", kind="cash", currency="USD", opening_balance="0.00"))).json()["id"]
    category = (await client.post("/categories", headers=web, json=dict(
        name="Services", type="expense"))).json()["id"]
    payload = dict(name="Hosting", wallet_id=wallet, category_id=category, amount="10.01",
                   cadence="month", interval_count=1, first_due="2024-01-31")
    created = await client.post("/plans/rules", headers=key(web), json=payload)
    assert created.status_code == 200
    path = "/plans/rules/" + str(created.json()["id"])
    query = "/plans?subscriptions=true&month=2024-03-01"

    async def overview():
        response = await client.get(query, headers=web)
        assert response.status_code == 200
        return response.json()

    async def post(action, body=None, headers=None, prefix=""):
        return await client.post(prefix + path + "/" + action, headers=key(headers or web), json=body)

    assert (await overview())["calendar"][0]["due"] == "2024-03-31"
    assert (await post("skip", dict(due="2024-01-31", version=1))).status_code == 200
    assert (await overview())["rules"][0]["next_due"] == "2024-02-29"
    body = dict(due="2024-02-29", confirm=True, version=2)
    result = await asyncio.gather(post("confirm", body), post("confirm", body, bot, "/bot"))
    assert sorted(r.status_code for r in result) == [200, 409]
    assert (await overview())["paid"] == [dict(currency="USD", type="expense", month="0.00", year="10.01")]

    preferences = (await client.get("/bot/timezone", headers=bot)).json()
    timezone = dict(timezone="America/New_York", version=preferences["version"])
    assert (await client.put("/bot/timezone", headers=bot, json=timezone)).status_code == 200
    current = (await overview())["rules"][0]
    assert (current["next_due"], current["local_zone"]) == ("2024-03-31", "America/New_York")
    revised = dict(payload, version=3, amount="12.34", first_due="2024-03-31", interval_count=2)
    assert (await post("edit", revised)).status_code == 200
    assert (await post("pause?version=4")).status_code == 200
    paused = await overview()
    assert paused["rules"][0]["enabled"] is False
    assert paused["calendar"] == [] and paused["forecast"] == []
    assert (await post("resume?version=5")).status_code == 200
    assert (await post("skip", dict(due="2024-03-31", version=6))).status_code == 200
    assert (await overview())["rules"][0]["next_due"] == "2024-05-31"
    assert (await post("archive?version=7")).status_code == 200
    final = await overview()
    assert final["rules"] == []
    assert final["paid"] == paused["paid"]

    daily = dict(payload, cadence="day", first_due="2024-03-10")
    created = await client.post("/plans/rules", headers=key(web), json=daily)
    assert created.status_code == 200
    path = "/plans/rules/" + str(created.json()["id"])
    for version, due, expected in [(1, "2024-03-10", "2024-03-10T05:00:00+00:00"),
                                   (2, "2024-03-11", "2024-03-11T04:00:00+00:00")]:
        result = await post("confirm", dict(due=due, version=version, confirm=True))
        assert result.status_code == 200
        with get_connection() as db:
            booked = db.execute("SELECT occurred_at FROM transactions WHERE id=%s",
                                (result.json()["id"],)).fetchone()[0]
        assert booked.astimezone(UTC).isoformat() == expected


async def test_reminder_claim_survives_missing_receipt(client, users, issue_token):
    from app import auth

    user = users[0]
    web = {"Authorization": "Bearer " + issue_token(user["sub"])}
    token = issue_token(azp=auth.BOT_CLIENT_ID,
                        resource_access={auth.KEYCLOAK_AUDIENCE: {"roles": ["telegram-bot"]}})
    bot = {"Authorization": "Bearer " + token}
    wallet = (await client.post("/wallets", headers=key(web), json=dict(
        name="One", kind="cash", currency="RUB", opening_balance="0.00"))).json()["id"]
    category = (await client.post("/categories", headers=web, json=dict(
        name="Services", type="expense"))).json()["id"]
    with get_connection() as db:
        today = db.execute("SELECT (now() AT TIME ZONE 'Europe/Moscow')::date").fetchone()[0]
    payload = dict(name="Hosting", wallet_id=wallet, category_id=category, amount="10.01",
                   cadence="month", first_due=today.isoformat(), remind_days=0)
    assert (await client.post("/plans/rules", headers=key(web), json=payload)).status_code == 200

    health_query = "SELECT * FROM public.finops_recurring_reminder_health()"
    with get_connection() as db:
        guarded, unconfirmed_age, unclaimed_delay = db.execute(health_query).fetchone()
        assert (guarded, unconfirmed_age) == (0, 0)
        assert unclaimed_delay >= 0

    path = "/bot/plans/reminders/claim"
    assert (await client.post(path, headers=web)).status_code == 403
    pair = await asyncio.gather(*(client.post(path, headers=bot) for _ in range(2)))
    assert all(r.status_code == 200 for r in pair)
    claim, = [claim for response in pair for claim in response.json()]
    assert claim["telegram_id"] == user["telegram_id"]
    assert (await client.post(path, headers=bot)).json() == []
    with get_connection() as db:
        assert db.execute("SELECT sent_at IS NULL FROM recurring_reminders").fetchone()[0]
        guarded, unconfirmed_age, unclaimed_delay = db.execute(health_query).fetchone()
        assert guarded == 1
        assert unconfirmed_age > 0
        assert unclaimed_delay == 0
    sent = f"/bot/plans/reminders/{claim['claim_id']}/sent"
    for _ in range(2):
        assert (await client.post(sent, headers=bot)).status_code == 204
    with get_connection() as db:
        assert db.execute("SELECT sent_at IS NOT NULL FROM recurring_reminders").fetchone()[0]
        assert db.execute(health_query).fetchone() == (1, 0, 0)
        assert db.execute("SELECT count(*) FROM transactions").fetchone()[0] == 0


def test_recurrence_keeps_leap_day_anchor():
    from datetime import date

    from app.recurrence import occurrences

    due = date(2024, 2, 29)
    assert list(occurrences(due, due, "year", 1, date(2025, 1, 1), date(2029, 1, 1))) == [
        date(2025, 2, 28), date(2026, 2, 28), date(2027, 2, 28), date(2028, 2, 29),
    ]
