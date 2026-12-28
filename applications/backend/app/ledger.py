"""Shared web and Telegram ledger endpoints. Never accept a client-selected owner."""
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from app.database import get_connection


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Name = Annotated[str, Field(min_length=1, max_length=100)]
Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
Icon = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


class NewWallet(Payload):
    name: Name
    kind: Literal["cash", "card", "savings", "deposit", "electronic", "custom"]
    currency: Literal["RUB", "USD", "EUR"]
    opening_balance: Decimal = Field(default=Decimal("0"), max_digits=16, decimal_places=2)
    icon: Icon = "wallet"
    color: Color = "#18765A"


class EditWallet(Payload):
    version: int = Field(ge=1, le=2**63-2)
    name: Name
    icon: Icon
    color: Color
    archived: bool


class Move(Payload):
    from_wallet: int = Field(gt=0, le=2**63-1)
    to_wallet: int = Field(gt=0, le=2**63-1)
    amount: Decimal = Field(gt=0, max_digits=16, decimal_places=2)


def scoped(db, uid):
    db.execute("SELECT set_config('finops.user_id', %s, true)", (str(uid),))
    db.execute("SET LOCAL lock_timeout = '2s'")
    db.execute("SET LOCAL statement_timeout = '5s'")
    return db.cursor(row_factory=dict_row)


def once(cur, uid, action, key, payload, create):
    # Serialize retries even before the first receipt exists.
    # Preserve pre-tag receipt bytes for requests that leave tags untouched.
    exclude = {"tags"} if hasattr(payload, "tags") and payload.tags is None else None
    digest = sha256(payload.model_dump_json(exclude=exclude).encode()).digest()
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"{uid}/{action}/{key}",))
    row = cur.execute("""SELECT payload_digest, resource_id FROM request_receipts
                         WHERE user_id=%s AND action=%s AND request_id=%s""",
                      (uid, action, key)).fetchone()
    if row:
        if row["payload_digest"] != digest:
            raise HTTPException(409, "Idempotency key already used for a different request")
        return {"id": row["resource_id"]}
    rid = create()
    cur.execute("""INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
                   VALUES (%s,%s,%s,%s,%s)""", (uid, action, key, digest, rid))
    return {"id": rid}


def ledger_router(identity):
    router = APIRouter(tags=["Ledger"])

    @router.get("/wallets/totals")
    def totals(user=Depends(identity)):
        uid = user["id"]
        with get_connection() as db, scoped(db, uid) as cur:
            return cur.execute("""
                WITH active AS (
                  SELECT id, currency, opening_balance FROM wallets
                  WHERE user_id=%(uid)s AND archived_at IS NULL
                ), amounts AS (
                  SELECT id, opening_balance AS amount FROM active
                  UNION ALL
                  SELECT t.wallet_id, CASE WHEN c.type='income' THEN t.amount ELSE -t.amount END
                  FROM transactions t JOIN categories c ON c.user_id=t.user_id AND c.id=t.category_id
                  WHERE t.user_id=%(uid)s AND t.deleted_at IS NULL AND t.wallet_id IS NOT NULL
                  UNION ALL SELECT to_wallet, amount FROM transfers WHERE user_id=%(uid)s
                  UNION ALL SELECT from_wallet, -amount FROM transfers WHERE user_id=%(uid)s
                )
                SELECT currency, count(DISTINCT a.id) AS accounts, sum(amount)::text AS balance
                FROM active a JOIN amounts USING (id) GROUP BY currency ORDER BY currency
            """, {"uid":uid}).fetchall()

    @router.get("/wallets")
    def wallets(user=Depends(identity), archived: bool = False,
                limit: int = Query(100, ge=1, le=200), after: int = Query(0, ge=0, le=2**63-1)):
        uid = user["id"]
        with get_connection() as db, scoped(db, uid) as cur:
            return cur.execute("""
                SELECT w.id,w.name,w.kind,w.currency,w.icon,w.color,w.version,
                       (w.archived_at IS NOT NULL) AS archived,
                       w.opening_balance::text AS opening_balance,
                       (w.opening_balance + coalesce((
                         SELECT sum(CASE WHEN c.type='income' THEN t.amount ELSE -t.amount END)
                         FROM transactions t JOIN categories c ON c.id=t.category_id AND c.user_id=t.user_id
                         WHERE t.user_id=w.user_id AND t.wallet_id=w.id AND t.deleted_at IS NULL
                       ),0) + coalesce((SELECT sum(amount) FROM transfers
                         WHERE user_id=w.user_id AND to_wallet=w.id),0)
                       - coalesce((SELECT sum(amount) FROM transfers
                         WHERE user_id=w.user_id AND from_wallet=w.id),0))::text AS balance
                FROM wallets w WHERE w.user_id=%s AND w.id>%s AND (w.archived_at IS NOT NULL)=%s
                ORDER BY w.id LIMIT %s
            """, (uid, after, archived, limit)).fetchall()

    @router.post("/wallets")
    def create_wallet(payload: NewWallet, key: Key, user=Depends(identity)):
        uid = user["id"]
        with get_connection() as db, scoped(db, uid) as cur:
            def insert():
                try:
                    return cur.execute("""
                        INSERT INTO wallets(user_id,name,kind,currency,opening_balance,icon,color)
                        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id
                    """, (uid, payload.name, payload.kind, payload.currency, payload.opening_balance,
                          payload.icon, payload.color)).fetchone()["id"]
                except UniqueViolation:
                    raise HTTPException(409, "Active wallet name already in use") from None
            return once(cur, uid, "wallet", key, payload, insert)

    @router.put("/wallets/{wallet_id}")
    def edit_wallet(wallet_id: int, payload: EditWallet, user=Depends(identity)):
        uid = user["id"]
        with get_connection() as db, scoped(db, uid) as cur:
            row = cur.execute("SELECT version FROM wallets WHERE user_id=%s AND id=%s FOR UPDATE",
                              (uid, wallet_id)).fetchone()
            if not row:
                raise HTTPException(404, "Wallet not found")
            if row["version"] != payload.version:
                raise HTTPException(409, "Wallet changed, reload it")
            try:
                return cur.execute("""
                    UPDATE wallets SET name=%s,icon=%s,color=%s,version=version+1,
                    archived_at=CASE WHEN %s THEN coalesce(archived_at,now()) ELSE NULL END
                    WHERE user_id=%s AND id=%s RETURNING id,version
                """, (payload.name,payload.icon,payload.color,payload.archived,uid,wallet_id)).fetchone()
            except UniqueViolation:
                raise HTTPException(409, "Active wallet name already in use") from None

    @router.post("/transfers")
    def transfer(payload: Move, key: Key, user=Depends(identity)):
        uid = user["id"]
        if payload.from_wallet == payload.to_wallet:
            raise HTTPException(422, "Choose different wallets")
        with get_connection() as db, scoped(db, uid) as cur:
            def insert():
                rows = cur.execute("""
                    SELECT currency FROM wallets WHERE user_id=%s AND id IN (%s,%s)
                    AND archived_at IS NULL ORDER BY id FOR UPDATE
                """, (uid,payload.from_wallet,payload.to_wallet)).fetchall()
                if len(rows) != 2:
                    raise HTTPException(404, "Active wallet not found")
                if rows[0]["currency"] != rows[1]["currency"]:
                    raise HTTPException(422, "Currency conversion is not supported")
                return cur.execute("""
                    INSERT INTO transfers(user_id,from_wallet,to_wallet,currency,amount,request_id)
                    VALUES (%s,%s,%s,%s,%s,%s) RETURNING id
                """, (uid,payload.from_wallet,payload.to_wallet,rows[0]["currency"],
                      payload.amount,key)).fetchone()["id"]
            return once(cur, uid, "transfer", key, payload, insert)

    return router
