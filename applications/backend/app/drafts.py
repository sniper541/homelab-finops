"""Store only the current choices. Never persist callback tokens or wallet lists."""
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, Field

from app.auth import get_bot_user
from app.database import get_connection
from app.ledger import Payload, scoped

router = APIRouter(prefix="/bot/draft")
Identifier = Annotated[int, Field(gt=0, le=2**63-1)]
UpdateKey = Annotated[int, Field(ge=0, le=2**63-1)]


class Draft(Payload):
    kind: Literal["income","expense","transfer"]
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    occurred_at: AwareDatetime | None = None
    wallet_id: Identifier | None = None
    category_id: Identifier | None = None
    from_wallet: Identifier | None = None
    to_wallet: Identifier | None = None
    exchange_rate: Decimal | None = Field(default=None, gt=0, max_digits=28, decimal_places=12)
    quick: bool = False
    description: str | None = Field(default=None, max_length=500)


@router.put("/{key}")
def put(key: UpdateKey, payload: Draft, user=Depends(get_bot_user)):
    uid = user["id"]
    body = payload.model_dump(mode="json", exclude_unset=True)
    if "\x00" in (payload.description or ""):
        raise HTTPException(422, "Invalid description")
    with get_connection() as db, scoped(db, uid) as cur:
        cur.execute("DELETE FROM bot_drafts WHERE user_id=%s AND (expires_at<=now() OR draft_key<>%s)",
                    (uid,key))
        cur.execute("""INSERT INTO bot_drafts(user_id,draft_key,body) VALUES (%s,%s,%s)
                       ON CONFLICT (user_id) DO UPDATE SET body=excluded.body
                       WHERE bot_drafts.draft_key=excluded.draft_key""",(uid,key,Jsonb(body)))
        if not cur.rowcount:
            raise HTTPException(409, "Draft changed")
    return {"ok":True}


@router.get("")
def get(response: Response, user=Depends(get_bot_user)):
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as db, scoped(db, user["id"]) as cur:
        cur.execute("DELETE FROM bot_drafts WHERE user_id=%s AND expires_at<=now()", (user["id"],))
        return cur.execute("""SELECT draft_key,body,
                              floor(extract(epoch FROM expires_at-now()))::int AS seconds
                              FROM bot_drafts WHERE user_id=%s AND expires_at>now()""",
                           (user["id"],)).fetchone()


@router.delete("/{key}")
def discard(key: UpdateKey, user=Depends(get_bot_user)):
    with get_connection() as db, scoped(db, user["id"]) as cur:
        row = cur.execute("""DELETE FROM bot_drafts WHERE user_id=%s AND draft_key=%s
                             RETURNING expires_at>now() AS valid""",(user["id"],key)).fetchone()
    return {"valid":bool(row and row["valid"])}
