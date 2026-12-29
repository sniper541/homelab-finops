"""Read-only projections and explicit, idempotent confirmations. No scheduler."""
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field, StrictBool

from app.auth import get_current_user, get_bot_user
from app.currencies import Currency
from app.database import get_connection
from app.kafka import publish_transaction_created
from app.ledger import Key, Payload, Name, scoped, once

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


class Confirm(Payload):
    confirm: StrictBool
    due: date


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


def overview(uid, month, response):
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
            rules=cur.execute("""
                SELECT r.id,w.name AS wallet,c.name,c.type,r.amount,r.currency,r.cadence,r.local_zone,
                    (r.next_due AT TIME ZONE r.local_zone)::date AS next_due,r.next_due<=now() AS due,
                    (w.archived_at IS NULL AND c.is_active) AS available
                FROM recurring_rules r JOIN categories c ON (c.id,c.user_id)=(r.category_id,r.user_id)
                JOIN wallets w ON (w.id,w.user_id)=(r.wallet_id,r.user_id)
                WHERE r.user_id=%s AND r.enabled ORDER BY r.next_due,r.id
            """,(uid,)).fetchall()
            for rule in rules:
                rule["amount"]=format(rule["amount"],".2f")
    return dict(month=start,timezone=zone,threshold=threshold,budgets=budgets,goals=goals,rules=rules)


@router.get("/plans")
def plans(response:Response,month:date|None=None,user=Depends(get_current_user)):
    return overview(user["id"],month,response)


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


@router.post("/plans/rules")
def rule(payload:Rule,key:Key,user=Depends(get_current_user)):
    uid=user["id"]
    if not 1900<=payload.first_due.year<=9998:
        raise HTTPException(422,"Invalid date")
    with get_connection() as db, scoped(db,uid) as cur:
        def create():
            currency=available(cur,uid,payload.wallet_id,payload.category_id)
            zone,_=settings(cur,uid)
            return cur.execute("""INSERT INTO recurring_rules(user_id,wallet_id,category_id,currency,amount,
                cadence,local_zone,next_due,enabled) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::timestamp AT TIME ZONE %s,true)
                RETURNING id""",(uid,payload.wallet_id,payload.category_id,currency,payload.amount,payload.cadence,
                                zone,payload.first_due,zone)).fetchone()["id"]
        return once(cur,uid,"plan.rule",key,payload,create)


@router.post("/plans/rules/{rule_id}/pause")
def pause(rule_id:Id,user=Depends(get_current_user)):
    uid=user["id"]
    with get_connection() as db, scoped(db,uid) as cur:
        if not cur.execute("UPDATE recurring_rules SET enabled=false WHERE user_id=%s AND id=%s RETURNING id",
                           (uid,rule_id)).fetchone():
            raise HTTPException(404,"Rule not found")
    return {"enabled":False}


@router.post("/plans/rules/{rule_id}/confirm")
def confirm(rule_id:Id,payload:Confirm,key:Key,user=Depends(get_current_user)):
    if not payload.confirm:
        raise HTTPException(422,"Confirmation required")
    uid=user["id"]
    event={}
    with get_connection() as db, scoped(db,uid) as cur:
        def insert():
            r=cur.execute("""SELECT *, (next_due AT TIME ZONE local_zone)::date AS d, next_due<=now() AS due
                FROM recurring_rules WHERE user_id=%s AND id=%s AND enabled FOR UPDATE""",(uid,rule_id)).fetchone()
            if not r:
                raise HTTPException(404,"Rule not found")
            if not r["due"] or r["d"]!=payload.due:
                raise HTTPException(409,"Not due or already recorded")
            available(cur,uid,r["wallet_id"],r["category_id"])
            row=cur.execute("""INSERT INTO transactions(user_id,category_id,amount,occurred_at,wallet_id,
                currency,source,recurring_rule_id,scheduled_for)
                VALUES (%s,%s,%s,%s,%s,%s,'recurring',%s,%s)
                RETURNING id,user_id,category_id,amount,currency,description,occurred_at,created_at""",
                (uid,r["category_id"],r["amount"],r["next_due"],r["wallet_id"],r["currency"],rule_id,r["next_due"])).fetchone()
            # Keep the original day after short months (31 Jan -> 29 Feb -> 31 Mar).
            cur.execute("""
                WITH anchor AS (
                  SELECT min(scheduled_for) AS first,count(*)::int AS n FROM transactions
                  WHERE user_id=%s AND recurring_rule_id=%s
                )
                UPDATE recurring_rules r SET next_due=
                  ((anchor.first AT TIME ZONE r.local_zone)+anchor.n * %s::interval) AT TIME ZONE r.local_zone
                FROM anchor WHERE r.id=%s AND r.user_id=%s
            """,(uid,rule_id,"1 "+r["cadence"],rule_id,uid))
            event.update(row,amount=float(row["amount"]))
            return row["id"]
        result=once(cur,uid,f"rule.{rule_id}",key,payload,insert)
    if event:
        publish_transaction_created(event)
    return result
