import os

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from decimal import Decimal
from typing import Literal

from app.auth import bot_telegram_id, get_bot_user, get_current_user
from app.database import DatabaseUnavailable, get_connection
from fastapi.responses import JSONResponse
from app.kafka import publish_transaction_created
from app.ledger import Key, ledger_router, once, scoped
from app.tags import clean_tags, replace_tags
from app.period import period_router
from app.preferences import router as preferences_router
from app.link import router as link_router
from app.personal import router as personal_router
from app.metrics import HTTPMetrics, metrics_lifespan

def reject_identity_override(request: Request):
    if "user_id" in request.query_params:
        raise HTTPException(status_code=422, detail="user_id is not a client-selectable identity")


app = FastAPI(title="FinOps API", dependencies=[Depends(reject_identity_override)], lifespan=metrics_lifespan)
app.add_middleware(HTTPMetrics)
app.include_router(link_router)
app.include_router(preferences_router)
bot = APIRouter(prefix="/bot", tags=["Telegram service"])


@app.exception_handler(DatabaseUnavailable)
async def unavailable(request, exc):
    return JSONResponse({"detail": "Database unavailable"}, status_code=503,
                        headers={"Retry-After": "2"})


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


cors_origins = [
    origin.strip()
    for origin in os.getenv(
        "WEB_CORS_ORIGINS",
        "https://app.sniper541.com,http://localhost:5173",
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

class UserRegisterRequest(RequestModel):
    telegram_username: str | None = Field(default=None, max_length=64)
    first_name: str | None = Field(default=None, max_length=128)

class CategoryCreateRequest(RequestModel):
    type: Literal["income", "expense"]
    name: str = Field(min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=32)


class CategoryUpdateRequest(RequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=32)


class TransactionCreateRequest(RequestModel):
    category_id: int
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    description: str | None = None


@app.get("/")
def root():
    return {
        "service": "finops-api",
        "status": "running"
    }


@app.get("/version")
def version():
    return {"version": "auto-cd-test"}

@app.get("/health/live")
def liveness():
    return {"status": "alive"}

@app.get("/health/ready")
def readiness():
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()

        return {"status": "ready"}

    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable")


@app.post("/transactions")
def create_transaction(payload: TransactionCreateRequest, current_user: dict = Depends(get_current_user)):
    return save_transaction(payload, current_user["id"])


def save_transaction(payload, uid, key=None):
    event = {}
    with get_connection() as db, scoped(db, uid) as cur:
        def insert():
            row = cur.execute("""
                INSERT INTO transactions(user_id, category_id, amount, description)
                SELECT %s, id, %s, %s FROM categories
                WHERE id=%s AND user_id=%s AND is_active
                RETURNING id,user_id,category_id,amount,description,occurred_at,created_at
            """, (uid, payload.amount, payload.description, payload.category_id, uid)).fetchone()
            if not row:
                raise HTTPException(400, "Invalid category")
            event.update(row, amount=float(row["amount"]))
            return row["id"]

        if key is None:
            insert()
        else:
            receipt = once(cur, uid, "telegram.entry", key, payload, insert)
            if not event:
                return {**receipt, "amount": float(payload.amount), "replayed": True}
    publish_transaction_created(event)
    return event


class Entry(RequestModel):
    tags: list[str] | None = Field(default=None, max_length=12)
    wallet_id: int = Field(gt=0, le=2**63-1)
    type: Literal["income", "expense"]
    category_id: int | None = Field(default=None, gt=0, le=2**63-1)
    new_category: str | None = Field(default=None, max_length=100)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    occurred_at: AwareDatetime
    description: str | None = Field(default=None, max_length=500)


class Revision(Entry):
    version: int = Field(ge=1, le=2**63-2)


@app.put("/entries/{entry_id}")
def revise_entry(entry_id: int, payload: Revision, key: Key, user: dict = Depends(get_current_user)):
    if not 0 < entry_id < 2**63:
        raise HTTPException(422, "Invalid entry")
    return write_entry(payload, key, user, entry_id)


@app.post("/entries")
def post_entry(payload: Entry, key: Key, user: dict = Depends(get_current_user)):
    return write_entry(payload, key, user)


def write_entry(payload, key, user, entry_id=None):
    uid = user["id"]
    tags = clean_tags(payload.tags)
    name = (payload.new_category or "").strip()
    if (payload.category_id is None) != bool(name) or "\x00" in name + (payload.description or ""):
        raise HTTPException(422, "Choose one category")
    event = {}
    with get_connection() as db, scoped(db, uid) as cur:
        def insert():
            if entry_id is not None:
                original = cur.execute("""
                    SELECT version, deleted_at, currency FROM transactions
                    WHERE id=%s AND user_id=%s FOR UPDATE
                """, (entry_id,uid)).fetchone()
                if not original:
                    raise HTTPException(404, "Entry not found")
                if original["deleted_at"] or original["version"] != payload.version:
                    raise HTTPException(409, "Entry changed")
                if original["currency"] not in (None, "RUB"):
                    raise HTTPException(422, "Currency change not supported")
            wallet = cur.execute("""
                SELECT currency FROM wallets WHERE user_id=%s AND id=%s
                AND archived_at IS NULL FOR SHARE
            """, (uid, payload.wallet_id)).fetchone()
            if not wallet:
                raise HTTPException(404, "Active wallet not found")
            if wallet["currency"] != "RUB":
                raise HTTPException(422, "Only RUB entries supported")
            if name:
                category = cur.execute("""
                    INSERT INTO categories(user_id,type,name) VALUES (%s,%s,%s)
                    ON CONFLICT (user_id,type,name) DO NOTHING RETURNING id
                """, (uid, payload.type, name)).fetchone()
                if not category:
                    raise HTTPException(409, "Category already exists")
            else:
                category = cur.execute("""
                    SELECT id FROM categories WHERE user_id=%s AND type=%s AND id=%s
                    AND is_active FOR SHARE
                """, (uid, payload.type, payload.category_id)).fetchone()
                if not category:
                    raise HTTPException(404, "Active category not found")
            if entry_id is not None:
                cur.execute("""
                    UPDATE transactions SET category_id=%s,amount=%s,description=%s,
                           occurred_at=%s,wallet_id=%s,currency='RUB',version=version+1,updated_at=now()
                    WHERE id=%s AND user_id=%s
                """, (category["id"],payload.amount,payload.description,payload.occurred_at,
                      payload.wallet_id,entry_id,uid))
                cur.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                               VALUES (%s,'entry.edit',%s,'allowed')""", (uid,key))
                replace_tags(cur, uid, entry_id, tags)
                return entry_id
            row = cur.execute("""
                INSERT INTO transactions(user_id,category_id,amount,description,occurred_at,
                                         wallet_id,currency,source)
                VALUES (%s,%s,%s,%s,%s,%s,'RUB','web')
                RETURNING id,user_id,category_id,amount,description,occurred_at,created_at
            """, (uid, category["id"], payload.amount, payload.description,
                  payload.occurred_at, payload.wallet_id)).fetchone()
            replace_tags(cur, uid, row["id"], tags)
            event.update(row, amount=float(row["amount"]))
            return row["id"]

        result = once(cur, uid, "entry" if entry_id is None else f"edit.{entry_id}", key, payload, insert)
    if event:
        publish_transaction_created(event)
    return result


class HistoryFilter(RequestModel):
    tag: str | None = Field(default=None, max_length=64)
    order: Literal["recent", "oldest", "largest", "smallest"] = "recent"
    limit: int = 100
    deleted: bool = False
    offset: int = 0
    search: str = ""
    kind: Literal["income", "expense"] | None = None


@app.post("/transactions/search")
def search_transactions(filters: HistoryFilter, current_user: dict = Depends(get_current_user)):
    # Keep financial search terms out of URL and access logs.
    return history(current_user=current_user, **filters.model_dump())


@app.get("/transactions")
def get_transactions(limit: int = 100, current_user: dict = Depends(get_current_user),
                     deleted: bool = False, offset: int = 0):
    return history(limit=limit, current_user=current_user, deleted=deleted, offset=offset)


def history(
    current_user: dict,
    limit: int = 100,
    deleted: bool = False,
    offset: int = 0,
    search: str = "",
    tag: str | None = None,
    order: str = "recent",
    kind: Literal["income", "expense"] | None = None,
):
    if not 1 <= limit <= 500 or not 0 <= offset <= 1000000 or len(search) > 100 or "\x00" in search:
        raise HTTPException(400, "Invalid page or search")
    term = search.strip()
    tag = clean_tags([tag])[0] if tag else None
    with get_connection() as conn:
        conn.execute("SET LOCAL statement_timeout = '5s'")
        conn.execute("SELECT set_config('finops.user_id',%s,true)",(str(current_user["id"]),))
        rows = conn.execute("""
            SELECT t.id, t.amount, t.description, t.occurred_at,
                   c.id, c.name, c.icon, c.type, t.version, t.deleted_at,
                   t.wallet_id, t.currency, t.source,
                   ARRAY(SELECT g.name FROM transaction_tags tt JOIN tags g ON (g.id,g.user_id)=(tt.tag_id,tt.user_id)
                         WHERE tt.transaction_id=t.id AND tt.user_id=t.user_id ORDER BY g.name)
            FROM transactions t
            JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
            WHERE t.user_id = %s AND (t.deleted_at IS NOT NULL) = %s
              AND (%s::text IS NULL OR c.type = %s)
              AND (%s = '' OR strpos(lower(coalesce(t.description,'')), lower(%s)) > 0
                           OR strpos(lower(c.name), lower(%s)) > 0
                           OR EXISTS (SELECT 1 FROM transaction_tags tt JOIN tags g
                                      ON (g.id,g.user_id)=(tt.tag_id,tt.user_id)
                                      WHERE tt.transaction_id=t.id AND tt.user_id=t.user_id
                                      AND strpos(lower(g.name),lower(%s))>0))
              AND (%s::text IS NULL OR EXISTS (SELECT 1 FROM transaction_tags tt JOIN tags g
                  ON (g.id,g.user_id)=(tt.tag_id,tt.user_id)
                  WHERE tt.transaction_id=t.id AND tt.user_id=t.user_id AND lower(g.name)=lower(%s)))
            ORDER BY CASE WHEN %s='largest' THEN t.amount END DESC,
                     CASE WHEN %s='smallest' THEN t.amount END ASC,
                     CASE WHEN %s='oldest' THEN t.occurred_at END ASC,
                     CASE WHEN %s='recent' THEN t.deleted_at END DESC,
                     t.occurred_at DESC, t.id DESC
            LIMIT %s OFFSET %s
        """, (current_user["id"], deleted, kind, kind, term, term, term, term, tag, tag, order, order, order, order, limit, offset)).fetchall()

    return [
        {
            "id": row[0], "amount": float(row[1]), "amount_text": str(row[1]),
            "description": row[2], "occurred_at": row[3],
            "category": {"id": row[4], "name": row[5], "icon": row[6], "type": row[7]},
            "version": row[8], "deleted_at": row[9], "wallet_id": row[10], "currency": row[11], "source": row[12], "tags": row[13],
        }
        for row in rows
    ]


def change_visibility(uid: int, transaction_id: int, version: int, *, restore: bool):
    if not (0 < transaction_id < 2**63 and 0 < version < 2**63-1):
        raise HTTPException(422, "Invalid transaction or version")
    with get_connection() as conn:
        conn.execute("SET LOCAL lock_timeout = '2s'")
        row = conn.execute("""
            UPDATE transactions
            SET deleted_at = CASE WHEN %s THEN NULL ELSE now() END,
                updated_at = now(), version = version + 1
            WHERE id = %s AND user_id = %s AND version = %s
              AND (deleted_at IS NOT NULL) = %s
            RETURNING version
        """, (restore, transaction_id, uid, version, restore)).fetchone()
        if row is None:
            owned = conn.execute("SELECT 1 FROM transactions WHERE id=%s AND user_id=%s",
                                 (transaction_id, uid)).fetchone()
            if owned:
                raise HTTPException(409, "Transaction changed. Refresh first")
            raise HTTPException(404, "Transaction not found")
    return {"status": "restored" if restore else "deleted", "version": row[0]}


@app.delete("/transactions/{transaction_id}")
def delete_transaction(transaction_id: int, version: int = 1, current_user: dict = Depends(get_current_user)):
    # Legacy clients may only delete an untouched record.
    return change_visibility(current_user["id"], transaction_id, version, restore=False)


# Separate POST path so a new client can never invoke hard deletion on an older API.
@app.post("/transactions/{transaction_id}/trash")
def trash_transaction(transaction_id: int, version: int, current_user: dict = Depends(get_current_user)):
    return change_visibility(current_user["id"], transaction_id, version, restore=False)


@app.post("/transactions/{transaction_id}/restore")
def restore_transaction(transaction_id: int, version: int, current_user: dict = Depends(get_current_user)):
    return change_visibility(current_user["id"], transaction_id, version, restore=True)


@bot.post("/users/register")
def register_user(payload: UserRegisterRequest, telegram_id: int = Depends(bot_telegram_id)):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (
                    telegram_id,
                    telegram_username,
                    first_name
                )
                VALUES (%s, %s, %s)
                ON CONFLICT (telegram_id)
                DO UPDATE SET
                    telegram_username = EXCLUDED.telegram_username,
                    first_name = EXCLUDED.first_name,
                    updated_at = now()
                WHERE users.is_active = TRUE
                RETURNING
                    id,
                    telegram_id,
                    telegram_username,
                    first_name,
                    is_active,
                    created_at,
                    updated_at
                """,
                (
                    telegram_id,
                    payload.telegram_username,
                    payload.first_name,
                ),
            )

            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=403, detail="User is inactive")

            cur.execute(
                """
                INSERT INTO user_settings (user_id)
                VALUES (%s)
                ON CONFLICT (user_id) DO NOTHING
                """,
                (row[0],),
            )

    return {
        "id": row[0],
        "telegram_id": row[1],
        "telegram_username": row[2],
        "first_name": row[3],
        "is_active": row[4],
        "created_at": row[5],
        "updated_at": row[6],
    }
@app.post("/categories")
def create_category(
    payload: CategoryCreateRequest,
    current_user: dict = Depends(get_current_user),
):
    if payload.type not in ("income", "expense"):
        raise HTTPException(
            status_code=400,
            detail="Category type must be income or expense",
        )

    user_id = current_user["id"]

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO categories (
                    user_id,
                    type,
                    name,
                    icon
                )
                VALUES (%s, %s, %s, %s)
                RETURNING
                    id,
                    user_id,
                    type,
                    name,
                    icon,
                    is_active,
                    created_at,
                    updated_at
                """,
                (
                    user_id,
                    payload.type,
                    payload.name,
                    payload.icon,
                ),
            )

            row = cur.fetchone()

    return {
        "id": row[0],
        "user_id": row[1],
        "type": row[2],
        "name": row[3],
        "icon": row[4],
        "is_active": row[5],
        "created_at": row[6],
        "updated_at": row[7],
    }

@app.get("/categories")
def get_categories(type: str | None = None, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    if type is not None and type not in ("income", "expense"):
        raise HTTPException(status_code=400, detail="Invalid category type")

    with get_connection() as conn:
        with conn.cursor() as cur:
            if type:
                cur.execute(
                    """
                    SELECT id, user_id, type, name, icon, is_active
                    FROM categories
                    WHERE user_id = %s
                      AND type = %s
                      AND is_active = true
                    ORDER BY name
                    """,
                    (user_id, type),
                )
            else:
                cur.execute(
                    """
                    SELECT id, user_id, type, name, icon, is_active
                    FROM categories
                    WHERE user_id = %s
                      AND is_active = true
                    ORDER BY type, name
                    """,
                    (user_id,),
                )

            rows = cur.fetchall()

    return [
        {
            "id": row[0],
            "user_id": row[1],
            "type": row[2],
            "name": row[3],
            "icon": row[4],
            "is_active": row[5],
        }
        for row in rows
    ]


@app.patch("/categories/{category_id}")
def update_category(category_id: int, payload: CategoryUpdateRequest, current_user: dict = Depends(get_current_user)):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE categories
                SET
                    name = COALESCE(%s, name),
                    icon = COALESCE(%s, icon),
                    updated_at = now()
                WHERE id = %s
                  AND user_id = %s
                  AND is_active = true
                RETURNING id, user_id, type, name, icon, is_active
                """,
                (
                    payload.name,
                    payload.icon,
                    category_id,
                    current_user["id"],
                ),
            )

            row = cur.fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Category not found")

    return {
        "id": row[0],
        "user_id": row[1],
        "type": row[2],
        "name": row[3],
        "icon": row[4],
        "is_active": row[5],
    }


@app.delete("/categories/{category_id}")
def delete_category(category_id: int, current_user: dict = Depends(get_current_user)):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE categories
                SET is_active = false,
                    updated_at = now()
                WHERE id = %s
                  AND user_id = %s
                  AND is_active = true
                RETURNING id
                """,
                (category_id, current_user["id"]),
            )

            row = cur.fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Category not found")

    return {"status": "deleted"}

@app.get("/reports/summary")
def report_summary(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COALESCE(SUM(
                        CASE WHEN c.type = 'income'
                        THEN t.amount ELSE 0 END
                    ), 0),
                    COALESCE(SUM(
                        CASE WHEN c.type = 'expense'
                        THEN t.amount ELSE 0 END
                    ), 0)
                FROM transactions t
                JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
                WHERE t.user_id = %s AND t.deleted_at IS NULL
                """,
                (user_id,),
            )

            row = cur.fetchone()

    income, expense = row  # PostgreSQL SUM(NUMERIC) returns Decimal.

    return {
        "income": income,
        "expense": expense,
        "balance": income - expense,
    }
@app.get("/auth/me")
def auth_me(response: Response, current_user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return current_user


# Separate authenticated service routes reuse the same ownership-enforcing operations.
# Neither browsers nor the bot can choose an internal FinOps user_id.
@bot.get("/categories")
def bot_categories(type: str | None = None, user: dict = Depends(get_bot_user)):
    return get_categories(type=type, current_user=user)


@bot.get("/transactions")
def bot_transactions(limit: int = 100, user: dict = Depends(get_bot_user)):
    return get_transactions(limit=limit, current_user=user)


@bot.post("/transactions")
def bot_transaction(payload: TransactionCreateRequest, key: Key, user: dict = Depends(get_bot_user)):
    return save_transaction(payload, user["id"], key)


@bot.get("/reports/summary")
def bot_summary(user: dict = Depends(get_bot_user)):
    return report_summary(current_user=user)


app.include_router(ledger_router(get_current_user))
bot.include_router(ledger_router(get_bot_user))
app.include_router(period_router(get_current_user))
bot.include_router(period_router(get_bot_user))
app.include_router(bot)
app.include_router(personal_router)
