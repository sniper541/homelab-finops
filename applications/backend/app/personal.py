"""On-demand ledger snapshot for an authenticated human. No files on the server."""
from threading import BoundedSemaphore
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg.errors import QueryCanceled

from app.auth import get_current_user
from app.database import get_connection
from app.ledger import scoped
from app.profile_limits import exports

router = APIRouter(tags=["Personal data"])
MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 10000
_slots = BoundedSemaphore(1)

# Explicit projections only. Never include request IDs, user IDs or external identities.
_QUERIES = {
    "categories": """SELECT id, name, type, icon, color, parent_id, sort_order, is_active
                     FROM categories WHERE user_id = %s ORDER BY id""",
    "wallets": """SELECT id, name, kind, currency, opening_balance::text AS opening_balance,
                         icon, color, archived_at, created_at
                  FROM wallets WHERE user_id = %s ORDER BY id""",
    "transactions": """SELECT id, category_id, wallet_id, amount::text AS amount, currency,
                              description, occurred_at, source, created_at, updated_at, deleted_at,
                       ARRAY(SELECT g.name FROM transaction_tags tt JOIN tags g
                             ON (g.id,g.user_id)=(tt.tag_id,tt.user_id)
                             WHERE tt.user_id=t.user_id AND tt.transaction_id=t.id ORDER BY g.name) AS tags
                       FROM transactions t WHERE user_id = %s ORDER BY id""",
    "transfers": """SELECT id, from_wallet, to_wallet, amount::text AS amount, currency, occurred_at,
                           coalesce(to_amount, amount)::text AS to_amount,
                           credit_currency AS to_currency, exchange_rate::text AS exchange_rate,
                           rate_observed_at, rate_source, rate_manual
                    FROM transfers WHERE user_id = %s ORDER BY id""",
}


def snapshot(uid: int) -> bytes:
    deadline = monotonic() + 10
    remaining = MAX_ROWS
    with get_connection() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        db.execute("SET LOCAL TIME ZONE 'UTC'")
        with scoped(db, uid) as cur:
            cur.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS ok",
                        (f"ledger-export/{uid}",))
            if not cur.fetchone()["ok"]:
                raise HTTPException(429, "Export already running")
            # Reject large free-text fields before row_to_json expands them in a fetch batch.
            cur.execute("""SELECT count(*) AS entries, coalesce(sum(n),0) AS size
                           FROM (SELECT octet_length(description) AS n FROM transactions
                                 WHERE user_id = %s LIMIT %s) AS sizes""", (uid, MAX_ROWS + 1))
            sizes = cur.fetchone()
            if sizes["size"] > MAX_BYTES or sizes["entries"] > MAX_ROWS:
                raise HTTPException(413, "Ledger exceeds export limit")
            cur.execute("SELECT transaction_timestamp() AS ts")
            timestamp = cur.fetchone()["ts"].isoformat()
        output = bytearray(('{"format":"finops-ledger-v1","generated_at":"' + timestamp + '"').encode())
        for name, query in _QUERIES.items():
            output.extend((',"' + name + '":[').encode())
            with db.cursor(name="export_rows") as rows:
                rows.itersize = 64
                rows.execute("SELECT row_to_json(item)::text FROM (" + query + ") item", (uid,))
                for index, (line,) in enumerate(rows):
                    if monotonic() > deadline:
                        raise HTTPException(503, "Export timed out")
                    remaining -= 1
                    if index:
                        output.extend(b",")
                    output.extend(line.encode())
                    if remaining < 0 or len(output) > MAX_BYTES:
                        raise HTTPException(413, "Ledger exceeds export limit")
            output.extend(b"]")
        output.extend(b"}")
        if len(output) > MAX_BYTES:
            raise HTTPException(413, "Ledger exceeds export limit")
        return bytes(output)


@router.get("/me/ledger.json", response_class=Response)
def export_ledger(user=Depends(get_current_user)):
    exports.check(user["id"])
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "Retry later", headers={"Retry-After": "10"})
    try:
        return Response(snapshot(user["id"]), media_type="application/json", headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": 'attachment; filename="finops-ledger.json"',
            "X-Content-Type-Options": "nosniff",
        })
    except QueryCanceled:
        raise HTTPException(503, "Export timed out") from None
    finally:
        _slots.release()
