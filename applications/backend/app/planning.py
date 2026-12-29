"""Read-only projections and explicit, idempotent confirmations. No scheduler."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field, StrictBool

from app.auth import get_current_user, get_bot_user, require_bot
from app.currencies import Currency
from app.database import get_connection
from app.kafka import publish_transaction_created
from app.ledger import Key, Payload, Name, scoped, once
from app.recurrence import occurrence, occurrences

router = APIRouter(tags=["Planning"])
Id = Annotated[int, Field(gt=0, le=2**63-1)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]


class Budget(Payload):
    month: date
    amount: Amount
    category_id: Id | None = None
    version: Id | None = None
    currency: Currency | None = None


class Goal(Payload):
    name: Name
    wallet_id: Id
    target: Amount
    due_date: date | None = None


class Rule(Payload):
    wallet_id: Id
    category_id: Id
    amount: Amount
    cadence: Literal["day","week","month","year"]
    first_due: date
    name: Name | None = None
    interval_count: Annotated[int, Field(strict=True, ge=1, le=365)] = 1
    remind_days: Annotated[int, Field(strict=True, ge=0, le=30)] | None = None


class RuleEdit(Rule):
    version: Id


class ScheduledDate(Payload):
    due: date
    version: Id | None = None


class Confirm(Payload):
    confirm: StrictBool
    due: date
    version: Id | None = None


def check_month(month):
    if month and (month.day != 1 or not 1900 <= month.year <= 9998):
        raise HTTPException(422, "Expected the first day of a month")


def settings(cur, uid):
    row=cur.execute("SELECT timezone,budget_alert_percent FROM user_settings WHERE user_id=%s",
                    (uid,)).fetchone()
    return (row["timezone"],row["budget_alert_percent"]) if row else ("Europe/Moscow",90)


def available(cur, uid, wallet_id=None, category_id=None, expense=False):
    wallet = None
    if wallet_id:
        wallet = cur.execute("""SELECT currency FROM wallets WHERE user_id=%s AND id=%s
            AND archived_at IS NULL FOR SHARE""", (uid, wallet_id)).fetchone()
        if not wallet:
            raise HTTPException(404, "Active wallet not found")
    if category_id and not cur.execute("""SELECT id FROM categories WHERE user_id=%s AND id=%s
        AND is_active AND (NOT %s OR type='expense') FOR SHARE""",(uid,category_id,expense)).fetchone():
        raise HTTPException(404,"Active category not found")
    return wallet["currency"] if wallet else None


# Legacy rules infer their anchor from the first ledger entry until the next write.
anchor_date = """coalesce(r.anchor_date,
    (SELECT min(t.scheduled_for) AT TIME ZONE r.local_zone
     FROM transactions t WHERE t.user_id=r.user_id AND t.recurring_rule_id=r.id)::date,
    (r.next_due AT TIME ZONE r.local_zone)::date)"""


def subscription_overview(cur, uid, start, zone, rules):
    year_start = start.replace(month=1)
    year_end = year_start.replace(year=start.year + 1)
    month_end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    forecast = defaultdict(Decimal)
    calendar = []
    for r in rules:
        if not (r["enabled"] and r["available"]):
            continue
        for due in occurrences(r["next_due"], r["anchor"], r["cadence"], r["interval_count"],
                               year_start, year_end):
            forecast["year", r["currency"], r["type"]] += r["amount"]
            if start <= due < month_end:
                forecast["month", r["currency"], r["type"]] += r["amount"]
                calendar.append(dict(due=due, rule_id=r["id"], name=r["name"], type=r["type"],
                                     currency=r["currency"], amount=format(r["amount"], ".2f")))
    paid = cur.execute("""
        SELECT t.currency, c.type, sum(t.amount) AS year,
               sum(t.amount) FILTER (WHERE t.occurred_at >= %s::timestamp AT TIME ZONE %s
                                     AND t.occurred_at < %s::timestamp AT TIME ZONE %s) AS month
        FROM transactions t JOIN categories c ON (c.id,c.user_id)=(t.category_id,t.user_id)
        WHERE t.user_id=%s AND t.recurring_rule_id IS NOT NULL AND t.deleted_at IS NULL
          AND t.occurred_at >= %s::timestamp AT TIME ZONE %s
          AND t.occurred_at < %s::timestamp AT TIME ZONE %s
        GROUP BY t.currency,c.type ORDER BY t.currency,c.type
    """, (start, zone, month_end, zone, uid, year_start, zone, year_end, zone)).fetchall()
    return dict(
        calendar=sorted(calendar, key=lambda row: (row["due"], row["rule_id"])),
        forecast=[dict(period=period, currency=currency, type=kind, amount=format(amount, ".2f"))
                  for (period, currency, kind), amount in sorted(forecast.items())],
        paid=[dict(currency=r["currency"], type=r["type"], month=format(r["month"] or 0, ".2f"),
                   year=format(r["year"], ".2f")) for r in paid],
    )


def overview(uid, month, response, *, subscriptions=False):
    check_month(month)
    response.headers["Cache-Control"]="private, no-store"
    with get_connection() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        with scoped(db,uid) as cur:
            zone,threshold=settings(cur,uid)
            start=cur.execute("""SELECT coalesce(%s::date,date_trunc('month',now() AT TIME ZONE %s)::date) AS d""",
                              (month,zone)).fetchone()["d"]
            budgets=cur.execute("""
                WITH expenses AS (
                    SELECT t.category_id,t.currency,sum(t.amount) AS spent
                    FROM transactions t JOIN categories c ON c.user_id=t.user_id AND c.id=t.category_id
                    WHERE t.user_id=%s AND t.currency IS NOT NULL AND t.deleted_at IS NULL AND c.type='expense'
                      AND t.occurred_at >= (%s::timestamp AT TIME ZONE %s)
                      AND t.occurred_at < ((%s::timestamp + interval '1 month') AT TIME ZONE %s)
                    GROUP BY t.currency, GROUPING SETS ((t.category_id),())
                )
                SELECT b.id,b.category_id,c.name,b.version,b.currency,b.amount,coalesce(e.spent,0) AS spent
                FROM monthly_budgets b LEFT JOIN categories c ON c.user_id=b.user_id AND c.id=b.category_id
                LEFT JOIN expenses e ON e.currency=b.currency AND e.category_id IS NOT DISTINCT FROM b.category_id
                WHERE b.user_id=%s AND b.period=%s
                ORDER BY b.currency,b.category_id NULLS FIRST
            """,(uid,start,zone,start,zone,uid,start)).fetchall()
            for item in budgets:
                used,limit=item["spent"],item["amount"]
                item["state"]="over" if used>limit else "near" if used*100>=limit*threshold else "ok"
                item.update(spent=format(used,".2f"),amount=format(limit,".2f"),remaining=format(limit-used,".2f"))
            goals=cur.execute("""
                SELECT g.id,g.name,g.due_date,g.version,g.currency,g.target,w.name AS wallet,
                    w.opening_balance + coalesce((SELECT sum(CASE WHEN c.type='income' THEN t.amount ELSE -t.amount END)
                       FROM transactions t JOIN categories c ON (c.id,c.user_id)=(t.category_id,t.user_id)
                       WHERE t.user_id=g.user_id AND t.wallet_id=g.wallet_id AND t.deleted_at IS NULL),0)
                    + coalesce((SELECT sum(coalesce(to_amount, amount)) FROM transfers WHERE user_id=g.user_id AND to_wallet=g.wallet_id),0)
                    - coalesce((SELECT sum(amount) FROM transfers WHERE user_id=g.user_id AND from_wallet=g.wallet_id),0)
                    AS balance
                FROM savings_goals g JOIN wallets w ON w.user_id=g.user_id AND w.id=g.wallet_id
                WHERE g.user_id=%s AND g.archived_at IS NULL ORDER BY g.due_date,g.id
            """,(uid,)).fetchall()
            for goal in goals:
                goal.update(balance=format(goal["balance"],".2f"),target=format(goal["target"],".2f"))
            rules=cur.execute(f"""
                SELECT r.id,w.name AS wallet,coalesce(r.name,c.name) AS name,c.type,r.amount,r.currency,
                    r.cadence,r.interval_count,r.version,r.enabled,r.remind_days,r.wallet_id,r.category_id,
                    {anchor_date} AS anchor,
                    %s::text AS local_zone,(r.next_due AT TIME ZONE r.local_zone)::date AS next_due,
                    (r.next_due AT TIME ZONE r.local_zone)::date <= (now() AT TIME ZONE %s)::date AS due,
                    (w.archived_at IS NULL AND c.is_active) AS available
                FROM recurring_rules r JOIN categories c ON (c.id,c.user_id)=(r.category_id,r.user_id)
                JOIN wallets w ON (w.id,w.user_id)=(r.wallet_id,r.user_id)
                WHERE r.user_id=%s AND r.archived_at IS NULL AND (r.enabled OR %s)
                ORDER BY r.next_due,r.id
            """,(zone,zone,uid,subscriptions)).fetchall()
            extra = subscription_overview(cur, uid, start, zone, rules) if subscriptions else {}
            for rule in rules:
                del rule["anchor"]
                rule["amount"]=format(rule["amount"],".2f")
    return dict(month=start,timezone=zone,threshold=threshold,budgets=budgets,goals=goals,rules=rules,**extra)


@router.get("/plans")
def plans(response:Response,month:date|None=None,subscriptions:bool=False,user=Depends(get_current_user)):
    return overview(user["id"],month,response,subscriptions=subscriptions)


@router.get("/bot/plans")
def bot_plans(response:Response,month:date|None=None,user=Depends(get_bot_user)):
    return overview(user["id"],month,response)


@router.post("/plans/budgets")
def budget(payload:Budget,key:Key,user=Depends(get_current_user)):
    uid=user["id"]
    check_month(payload.month)
    with get_connection() as db, scoped(db,uid) as cur:
        def save():
            available(cur,uid,category_id=payload.category_id,expense=True)
            row=cur.execute("""INSERT INTO monthly_budgets AS b(user_id,period,category_id,currency,amount)
                VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (user_id,period,currency,category_id) DO UPDATE
                SET amount=excluded.amount,version=b.version+1 WHERE b.version=%s RETURNING id,version
            """,(uid,payload.month,payload.category_id,payload.currency or "RUB",payload.amount,payload.version)).fetchone()
            if not row or (payload.version is not None and row["version"]==1):
                raise HTTPException(409,"Reload budget")
            return row["id"]
        return once(cur,uid,"plan.budget",key,payload,save)


@router.post("/plans/goals")
def goal(payload:Goal,key:Key,user=Depends(get_current_user)):
    uid=user["id"]
    if "\x00" in payload.name:
        raise HTTPException(422,"Invalid name")
    with get_connection() as db, scoped(db,uid) as cur:
        def create():
            currency=available(cur,uid,payload.wallet_id)
            return cur.execute("""INSERT INTO savings_goals(user_id,name,wallet_id,currency,target,due_date)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                (uid,payload.name,payload.wallet_id,currency,payload.target,payload.due_date)).fetchone()["id"]
        return once(cur,uid,"plan.goal",key,payload,create)


@router.post("/plans/goals/{goal_id}/archive")
def archive(goal_id:Id,version:Id,user=Depends(get_current_user)):
    uid=user["id"]
    with get_connection() as db, scoped(db,uid) as cur:
        if not cur.execute("""UPDATE savings_goals SET archived_at=now(),version=version+1
            WHERE id=%s AND user_id=%s AND version=%s AND archived_at IS NULL RETURNING id""",
            (goal_id,uid,version)).fetchone():
            raise HTTPException(409,"Goal changed")
    return {"archived":True}


def validate_rule(payload):
    if not 1900 <= payload.first_due.year <= 9998:
        raise HTTPException(422, "Invalid date")


@router.post("/plans/rules")
def rule(payload: Rule, key: Key, user=Depends(get_current_user)):
    validate_rule(payload)
    uid = user["id"]
    with get_connection() as db, scoped(db, uid) as cur:
        def create():
            currency = available(cur, uid, payload.wallet_id, payload.category_id)
            return cur.execute("""
                INSERT INTO recurring_rules(user_id,wallet_id,category_id,currency,amount,cadence,
                    local_zone,next_due,enabled,name,anchor_date,interval_count,remind_days)
                VALUES (%s,%s,%s,%s,%s,%s,'UTC',%s::timestamp AT TIME ZONE 'UTC',
                        true,%s,%s,%s,%s) RETURNING id
            """, (uid, payload.wallet_id, payload.category_id, currency, payload.amount, payload.cadence,
                  payload.first_due, payload.name, payload.first_due, payload.interval_count,
                  payload.remind_days)).fetchone()["id"]
        return once(cur, uid, "plan.rule", key, payload, create,
                    legacy_defaults={"name": None, "interval_count": 1, "remind_days": None})


def lock_rule(cur, uid, rule_id, version=None):
    row = cur.execute(f"""
        SELECT r.*, {anchor_date} AS anchor, (r.next_due AT TIME ZONE r.local_zone)::date AS d,
               (SELECT max(t.scheduled_for) AT TIME ZONE r.local_zone FROM transactions t
                WHERE t.user_id=r.user_id AND t.recurring_rule_id=r.id)::date AS last_payment
        FROM recurring_rules r WHERE r.user_id=%s AND r.id=%s AND r.archived_at IS NULL
        FOR UPDATE OF r
    """, (uid, rule_id)).fetchone()
    if not row:
        raise HTTPException(404, "Rule not found")
    if version is not None and version != row["version"]:
        raise HTTPException(409, "Schedule changed")
    return row


@router.post("/plans/rules/{rule_id}/edit")
def edit_rule(rule_id: Id, payload: RuleEdit, key: Key, user=Depends(get_current_user)):
    validate_rule(payload)
    uid = user["id"]
    with get_connection() as db, scoped(db, uid) as cur:
        def update():
            row = lock_rule(cur, uid, rule_id, payload.version)
            if row["last_payment"] and payload.first_due <= row["last_payment"]:
                raise HTTPException(409, "Next date must follow the last recorded payment")
            currency = available(cur, uid, payload.wallet_id, payload.category_id)
            # Preserve the original calendar anchor when the payment date stays the same.
            anchor = row["anchor"] if payload.first_due == row["d"] and payload.cadence == row["cadence"] else payload.first_due
            cur.execute("""
                UPDATE recurring_rules SET name=%s,wallet_id=%s,category_id=%s,currency=%s,amount=%s,
                    cadence=%s,interval_count=%s,remind_days=%s,anchor_date=%s,
                    next_due=%s::timestamp AT TIME ZONE local_zone,version=version+1
                WHERE user_id=%s AND id=%s
            """, (payload.name, payload.wallet_id, payload.category_id, currency, payload.amount,
                  payload.cadence, payload.interval_count, payload.remind_days, anchor,
                  payload.first_due, uid, rule_id))
            return rule_id
        return once(cur, uid, f"rule.edit.{rule_id}", key, payload, update)


def set_rule_state(uid, rule_id, action, version):
    with get_connection() as db, scoped(db, uid) as cur:
        row = lock_rule(cur, uid, rule_id, version)
        enabled = action == "resume"
        if action == "archive" or row["enabled"] != enabled:
            cur.execute("""
                UPDATE recurring_rules SET enabled=%s,version=version+1,
                    archived_at=CASE WHEN %s THEN now() END WHERE user_id=%s AND id=%s
            """, (enabled, action == "archive", uid, rule_id))
    return {"enabled": enabled}


@router.post("/plans/rules/{rule_id}/pause")
def pause(rule_id: Id, version: Id | None = None, user=Depends(get_current_user)):
    return set_rule_state(user["id"], rule_id, "pause", version)


@router.post("/plans/rules/{rule_id}/resume")
def resume_rule(rule_id: Id, version: Id, user=Depends(get_current_user)):
    return set_rule_state(user["id"], rule_id, "resume", version)


@router.post("/plans/rules/{rule_id}/archive")
def archive_rule(rule_id: Id, version: Id, user=Depends(get_current_user)):
    return set_rule_state(user["id"], rule_id, "archive", version)


def pending_rule(cur, uid, rule_id, payload):
    row = lock_rule(cur, uid, rule_id, payload.version)
    if not row["enabled"]:
        raise HTTPException(404, "Rule not found")
    if row["d"] != payload.due:
        raise HTTPException(409, "Schedule changed")
    return row


def advance_rule(cur, uid, rule_id, row):
    try:
        next_date = occurrence(row["d"], row["anchor"], row["cadence"], row["interval_count"], 1)
    except (ValueError, OverflowError):
        next_date = None
    if next_date is None or next_date.year > 9998:
        cur.execute("""
            UPDATE recurring_rules SET enabled=false,archived_at=now(),version=version+1
            WHERE user_id=%s AND id=%s
        """, (uid, rule_id))
    else:
        cur.execute("""
            UPDATE recurring_rules SET next_due=%s::timestamp AT TIME ZONE local_zone,
                anchor_date=%s,version=version+1 WHERE user_id=%s AND id=%s
        """, (next_date, row["anchor"], uid, rule_id))


@router.post("/plans/rules/{rule_id}/skip")
def skip_rule(rule_id: Id, payload: ScheduledDate, key: Key, user=Depends(get_current_user)):
    uid = user["id"]
    with get_connection() as db, scoped(db, uid) as cur:
        def skip():
            row = pending_rule(cur, uid, rule_id, payload)
            advance_rule(cur, uid, rule_id, row)
            return rule_id
        return once(cur, uid, f"rule.skip.{rule_id}", key, payload, skip)


def record_payment(uid, rule_id, payload, key):
    if not payload.confirm:
        raise HTTPException(422, "Confirmation required")
    event = {}
    with get_connection() as db, scoped(db, uid) as cur:
        def insert():
            r = pending_rule(cur, uid, rule_id, payload)
            zone, _ = settings(cur, uid)
            today = cur.execute("SELECT (now() AT TIME ZONE %s)::date AS d", (zone,)).fetchone()["d"]
            if r["d"] > today or (r["last_payment"] and r["d"] <= r["last_payment"]):
                raise HTTPException(409, "Not due or already recorded")
            available(cur, uid, r["wallet_id"], r["category_id"])
            row = cur.execute("""
                INSERT INTO transactions(user_id,category_id,amount,occurred_at,wallet_id,
                    currency,source,recurring_rule_id,scheduled_for,description)
                VALUES (%s,%s,%s,%s::timestamp AT TIME ZONE %s,%s,%s,'recurring',%s,%s,%s)
                RETURNING id,user_id,category_id,amount,currency,description,occurred_at,created_at
            """, (uid, r["category_id"], r["amount"], r["d"], zone, r["wallet_id"], r["currency"],
                  rule_id, r["next_due"], r["name"])).fetchone()
            advance_rule(cur, uid, rule_id, r)
            event.update(row, amount=float(row["amount"]))
            return row["id"]
        result = once(cur, uid, f"rule.{rule_id}", key, payload, insert, legacy_defaults={"version": None})
    if event:
        publish_transaction_created(event)
    return result


@router.post("/plans/rules/{rule_id}/confirm")
def confirm(rule_id: Id, payload: Confirm, key: Key, user=Depends(get_current_user)):
    return record_payment(user["id"], rule_id, payload, key)


@router.post("/bot/plans/reminders/claim", dependencies=[Depends(require_bot)])
def claim_reminders(response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as db:
        db.execute("SET LOCAL statement_timeout = '5s'")
        rows = db.execute("SELECT claim_id, telegram_id FROM public.claim_recurring_reminders()").fetchall()
    # Persist the claim before any send. A claim without sent_at has an unknown outcome.
    return [dict(claim_id=claim_id, telegram_id=telegram_id) for claim_id, telegram_id in rows]


@router.post("/bot/plans/reminders/{claim_id}/sent", status_code=204, dependencies=[Depends(require_bot)])
def mark_reminder_sent(claim_id: UUID):
    with get_connection() as db:
        db.execute("SET LOCAL statement_timeout = '5s'")
        db.execute("SELECT public.mark_recurring_reminder_sent(%s)", (claim_id,))


@router.post("/bot/plans/rules/{rule_id}/confirm")
def bot_confirm(rule_id: Id, payload: Confirm, key: Key, user=Depends(get_bot_user)):
    return record_payment(user["id"], rule_id, payload, key)
