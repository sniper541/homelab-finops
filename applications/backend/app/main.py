from datetime import date
import os

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from decimal import Decimal
from typing import Literal

from app.auth import bot_telegram_id, get_bot_user, get_current_user
from app.database import DatabaseUnavailable, get_connection
from fastapi.responses import JSONResponse
from app.ledger import Key, ledger_router, once, scoped
from app import categories as library
from app.categories import defaults as default_categories, get_categories, router as categories_router
from app.tags import clean_tags, replace_tags
from app.period import period_router
from app.administration import router as administration_router
from app.controls import router as controls_router
from app.csv_import import router as csv_router
from app.planning import router as planning_router
from app import preferences as profile
from app.preferences import router as preferences_router
from app.drafts import router as drafts_router
from app.link import router as link_router
from app.native_enrollment import router as native_enrollment_router
from app.miniapp import router as miniapp_router
from app.native_login import recovery_bot_router, router as native_login_router
from app.native_mfa import router as native_mfa_router
from app.personal import router as personal_router
from app.metrics import HTTPMetrics, metrics_lifespan
from app.request_limits import RequestBodyLimit
from app.profile_limits import reports
from app.registration import admit_telegram_profile

def reject_identity_override(request: Request):
    if "user_id" in request.query_params:
        raise HTTPException(status_code=422, detail="user_id is not a client-selectable identity")


app = FastAPI(title="FinOps API", dependencies=[Depends(reject_identity_override)], lifespan=metrics_lifespan)
app.include_router(link_router)
app.include_router(native_enrollment_router)
app.include_router(native_mfa_router)
app.include_router(native_login_router)
app.include_router(recovery_bot_router)
app.include_router(miniapp_router)
app.include_router(administration_router)
app.include_router(controls_router)
app.include_router(drafts_router)
app.include_router(preferences_router)
app.include_router(planning_router)
app.include_router(csv_router)
app.include_router(categories_router)
bot = APIRouter(prefix="/bot", tags=["Telegram service"])


@app.exception_handler(DatabaseUnavailable)
async def unavailable(request, exc):
    return JSONResponse({"detail": "Database unavailable"}, status_code=503,
                        headers={"Retry-After": "2"})


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, _exc):
    return JSONResponse({"detail": "Invalid request"}, status_code=422,
                        headers={"Cache-Control": "no-store"})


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

app.add_middleware(RequestBodyLimit)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Retry-After", "X-Request-ID"],
)
app.add_middleware(HTTPMetrics)

class UserRegisterRequest(RequestModel):
    telegram_username: str | None = Field(default=None, max_length=64)
    first_name: str | None = Field(default=None, max_length=128)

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
    created = {}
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
            created.update(row, amount=float(row["amount"]))
            return row["id"]

        if key is None:
            insert()
        else:
            receipt = once(cur, uid, "telegram.entry", key, payload, insert)
            if not created:
                return {**receipt, "amount": float(payload.amount), "replayed": True}
    return created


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


class BotTimezone(RequestModel):
    timezone: str = Field(max_length=64, pattern=r"^(UTC|[A-Za-z]+/[A-Za-z0-9_+/-]+)$")
    version: AwareDatetime | None


@bot.get("/timezone")
def bot_timezone(response: Response, user: dict = Depends(get_bot_user)):
    response.headers["Cache-Control"] = "private, no-store"
    row = profile.preferences(user)
    return {"timezone":row["timezone"], "version":row["version"]}


@bot.put("/timezone")
def update_bot_timezone(payload: BotTimezone, user: dict = Depends(get_bot_user)):
    current = profile.preferences(user)
    if current["version"] != payload.version:
        raise HTTPException(409, "Reload preferences")
    settings = profile.Settings(display_name=current["display_name"], timezone=payload.timezone,
                                version=payload.version)
    row = profile.save(settings,user)
    return {"timezone":row["timezone"], "version":row["version"]}


@bot.post("/entries")
def bot_entry(payload: Entry, key: Key, user: dict = Depends(get_bot_user)):
    return write_entry(payload, key, user, origin="telegram")


class ExpenseBatch(RequestModel):
    entries: list[Entry] = Field(min_length=1, max_length=50)


@bot.post("/entries/batch")
def bot_expense_batch(payload: ExpenseBatch, key: Key, user: dict = Depends(get_bot_user)):
    if any(entry.type != "expense" or entry.category_id is None or entry.new_category is not None
           for entry in payload.entries):
        raise HTTPException(422, "Choose an existing expense category for each entry")
    return write_entry(payload, key, user, origin="telegram")


@bot.post("/categories/defaults")
def bot_defaults(user: dict = Depends(get_bot_user)):
    return default_categories(user)


def write_entry(payload, key, user, entry_id=None, origin="web"):
    uid = user["id"]
    with get_connection() as db, scoped(db, uid) as cur:
        def insert(payload):
            tags = clean_tags(payload.tags)
            name = (payload.new_category or "").strip()
            if (payload.category_id is None) != bool(name) or "\x00" in name + (payload.description or ""):
                raise HTTPException(422, "Choose one category")
            if entry_id is not None:
                original = cur.execute("""
                    SELECT version, deleted_at, currency FROM transactions
                    WHERE id=%s AND user_id=%s FOR UPDATE
                """, (entry_id,uid)).fetchone()
                if not original:
                    raise HTTPException(404, "Entry not found")
                if original["deleted_at"] or original["version"] != payload.version:
                    raise HTTPException(409, "Entry changed")
            wallet = cur.execute("""
                SELECT currency FROM wallets WHERE user_id=%s AND id=%s
                AND archived_at IS NULL FOR SHARE
            """, (uid, payload.wallet_id)).fetchone()
            if not wallet:
                raise HTTPException(404, "Active wallet not found")
            currency = wallet["currency"]
            if entry_id is not None and original["currency"] not in (None, currency):
                raise HTTPException(422, "Currency change not supported")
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
                           occurred_at=%s,wallet_id=%s,currency=%s,version=version+1,updated_at=now()
                    WHERE id=%s AND user_id=%s
                """, (category["id"],payload.amount,payload.description,payload.occurred_at,
                      payload.wallet_id,currency,entry_id,uid))
                cur.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                               VALUES (%s,'entry.edit',%s,'allowed')""", (uid,key))
                replace_tags(cur, uid, entry_id, tags)
                return entry_id
            row = cur.execute("""
                INSERT INTO transactions(user_id,category_id,amount,description,occurred_at,
                                         wallet_id,currency,source)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING id
            """, (uid, category["id"], payload.amount, payload.description,
                  payload.occurred_at, payload.wallet_id, currency, origin)).fetchone()
            replace_tags(cur, uid, row["id"], tags)
            return row["id"]

        if isinstance(payload, ExpenseBatch):
            def insert_batch():
                ids = [insert(entry) for entry in payload.entries]
                return ids[0]

            once(cur, uid, "telegram.expense_batch", key, payload, insert_batch)
            return {"count": len(payload.entries)}

        action = "telegram.wallet" if origin == "telegram" else "entry"
        return once(cur, uid, action if entry_id is None else f"edit.{entry_id}", key, payload,
                    lambda: insert(payload))


class HistoryFilter(RequestModel):
    currency: str | None = Field(default=None, pattern=r"^([A-Z]{3}|legacy)$")
    tag: str | None = Field(default=None, max_length=64)
    order: Literal["recent", "oldest", "largest", "smallest"] = "recent"
    limit: int = 100
    deleted: bool = False
    offset: int = 0
    search: str = ""
    kind: Literal["income", "expense"] | None = None
    wallet_id: int | None = Field(default=None, gt=0, le=2**63-1)
    category_id: int | None = Field(default=None, gt=0, le=2**63-1)
    start: date | None = None
    end: date | None = None


@bot.post("/transactions/search")
def bot_history(filters: HistoryFilter, user: dict = Depends(get_bot_user)):
    return history(current_user=user, **filters.model_dump())


@bot.post("/transactions/{transaction_id}/trash")
def bot_trash(transaction_id: int, version: int, user: dict = Depends(get_bot_user)):
    return change_visibility(user["id"], transaction_id, version, restore=False)


@bot.post("/transactions/{transaction_id}/restore")
def bot_restore(transaction_id: int, version: int, user: dict = Depends(get_bot_user)):
    return change_visibility(user["id"], transaction_id, version, restore=True)


@bot.put("/entries/{entry_id}")
def bot_edit(entry_id: int, payload: Revision, key: Key, user: dict = Depends(get_bot_user)):
    if not 0 < entry_id < 2**63:
        raise HTTPException(422, "Invalid entry")
    return write_entry(payload, key, user, entry_id)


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
    wallet_id=None, category_id=None, start=None, end=None, currency=None,
):
    if (start is None) != (end is None) or (start and (start>end or start.year<1900 or end.year>9998)):
        raise HTTPException(422, "Invalid history range")
    if not 1 <= limit <= 500 or not 0 <= offset <= 1000000 or len(search) > 100 or "\x00" in search:
        raise HTTPException(400, "Invalid page or search")
    term = search.strip()
    tag = clean_tags([tag])[0] if tag else None
    with get_connection() as conn:
        conn.execute("SET LOCAL statement_timeout = '5s'")
        conn.execute("SELECT set_config('finops.user_id',%s,true)",(str(current_user["id"]),))
        rows = conn.execute("""
            WITH prefs AS (
                SELECT coalesce((SELECT timezone FROM user_settings WHERE user_id=%s),'Europe/Moscow') AS zone
            )
            SELECT t.id, t.amount, t.description, t.occurred_at,
                   c.id, c.name, c.icon, c.type, t.version, t.deleted_at,
                   t.wallet_id, t.currency, t.source,
                   ARRAY(SELECT g.name FROM transaction_tags tt JOIN tags g ON (g.id,g.user_id)=(tt.tag_id,tt.user_id)
                         WHERE tt.transaction_id=t.id AND tt.user_id=t.user_id ORDER BY g.name),
                   w.name, to_char(t.occurred_at AT TIME ZONE prefs.zone,'YYYY-MM-DD HH24:MI'),prefs.zone
            FROM transactions t CROSS JOIN prefs
            LEFT JOIN wallets w ON w.user_id=t.user_id AND w.id=t.wallet_id
            JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
            WHERE t.user_id = %s AND (t.deleted_at IS NOT NULL) = %s
              AND (%s::text IS NULL OR t.currency=%s OR (%s::text='legacy' AND t.currency IS NULL))
              AND (%s::bigint IS NULL OR t.wallet_id=%s)
              AND (%s::bigint IS NULL OR t.category_id=%s)
              AND (%s::date IS NULL OR (t.occurred_at >= (%s::date::timestamp AT TIME ZONE prefs.zone)
                AND t.occurred_at < ((%s::date+1)::timestamp AT TIME ZONE prefs.zone)))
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
        """, (current_user["id"], current_user["id"], deleted, currency, currency, currency, wallet_id, wallet_id, category_id,
              category_id, start, start, end, kind, kind, term, term, term, term, tag, tag, order, order, order, order, limit, offset)).fetchall()

    return [
        {
            "id": row[0], "amount": float(row[1]), "amount_text": str(row[1]),
            "description": row[2], "occurred_at": row[3],
            "category": {"id": row[4], "name": row[5], "icon": row[6], "type": row[7]},
            "version": row[8], "deleted_at": row[9], "wallet_id": row[10], "currency": row[11], "source": row[12], "tags": row[13],
            "wallet_name": row[14], "local_time": row[15], "timezone": row[16],
        }
        for row in rows
    ]


def change_visibility(uid: int, transaction_id: int, version: int, *, restore: bool):
    if not (0 < transaction_id < 2**63 and 0 < version < 2**63-1):
        raise HTTPException(422, "Invalid transaction or version")
    with get_connection() as conn, scoped(conn, uid):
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
            admit_telegram_profile(cur, telegram_id)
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


@app.get("/reports/summary")
def report_summary(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    reports.check(user_id)
    with get_connection() as conn, scoped(conn, user_id):
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    t.currency,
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
                GROUP BY t.currency ORDER BY t.currency NULLS LAST
                """,
                (user_id,),
            )
            rows = cur.fetchall()

    if len(rows) <= 1:
        _, income, expense = rows[0] if rows else (None, Decimal(0), Decimal(0))
        return {"income": income, "expense": expense, "balance": income - expense}
    return {
        "income": None,
        "expense": None,
        "balance": None,
        "currencies": [
            {"currency": currency, "income": income, "expense": expense, "balance": income - expense}
            for currency, income, expense in rows
        ],
    }
@app.get("/auth/me")
def auth_me(response: Response, current_user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return current_user


# Separate authenticated service routes reuse the same ownership-enforcing operations.
# Neither browsers nor the bot can choose an internal FinOps user_id.
@bot.get("/categories")
def bot_categories(type: str | None = None, archived: bool = False, user: dict = Depends(get_bot_user)):
    return get_categories(type=type, current_user=user, archived=archived)


@bot.post("/categories")
def bot_create_category(payload: library.CategoryCreateRequest, user: dict = Depends(get_bot_user)):
    return library.create(payload, user)


@bot.patch("/categories/{category_id}")
def bot_edit_category(category_id: int, payload: library.CategoryUpdateRequest,
                      user: dict = Depends(get_bot_user)):
    if not payload.version:
        raise HTTPException(422, "Category version required")
    return library.patch(category_id, payload, user)


@bot.delete("/categories/{category_id}")
def bot_archive_category(category_id: int, version: AwareDatetime, user: dict = Depends(get_bot_user)):
    return library.visibility(user["id"], category_id, False, version)


@bot.post("/categories/{category_id}/restore")
def bot_restore_category(category_id: int, version: AwareDatetime, user: dict = Depends(get_bot_user)):
    return library.visibility(user["id"], category_id, True, version)


@bot.get("/transactions")
def bot_transactions(limit: int = 100, user: dict = Depends(get_bot_user)):
    return get_transactions(limit=limit, current_user=user)


@bot.post("/transactions")
def bot_transaction(payload: TransactionCreateRequest, key: Key, user: dict = Depends(get_bot_user)):
    return save_transaction(payload, user["id"], key)


@bot.get("/reports/summary")
def bot_summary(user: dict = Depends(get_bot_user)):
    return report_summary(current_user=user)


app.include_router(ledger_router(get_current_user, allow_wallet_delete=True))
bot.include_router(ledger_router(get_bot_user))
app.include_router(period_router(get_current_user, downloads=True))
bot.include_router(period_router(get_bot_user))
app.include_router(bot)
app.include_router(personal_router)
