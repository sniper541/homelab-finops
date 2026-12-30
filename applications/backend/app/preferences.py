"""Private settings and reversible requests for manual erasure review."""
from hashlib import sha256
from unicodedata import category
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool

from app.auth import get_current_user, verify_browser_access
from app.currencies import Currency
from app.database import get_connection
from app.ledger import Key, scoped
from app.miniapp_session import MINIAPP_CLIENT


def browser(response: Response, payload=Depends(verify_browser_access)):
    response.headers["Cache-Control"] = "private, no-store"
    if payload.get("azp") not in {"finops-web", MINIAPP_CLIENT}:
        raise HTTPException(403, "Web session required")


router = APIRouter(prefix="/me", dependencies=[Depends(browser)])


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Settings(Request):
    display_name: str | None = Field(max_length=80)
    timezone: str = Field(max_length=64, pattern=r"^(UTC|[A-Za-z]+/[A-Za-z0-9_+/-]+)$")
    version: AwareDatetime | None
    base_currency: Currency | None = None
    contact_email: str | None = Field(default=None, max_length=254, pattern=r"^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$")


class Confirm(Request):
    confirm: StrictBool


class Cancel(Request):
    request_id: UUID


@router.get("/preferences")
def preferences(user=Depends(get_current_user)):
    with get_connection() as db, scoped(db, user["id"]) as cur:
        return cur.execute("""SELECT display_name,timezone,base_currency,contact_email,updated_at AS version
                              FROM user_settings WHERE user_id=%s""", (user["id"],)).fetchone() or {
            "display_name": None, "timezone": "Europe/Moscow", "base_currency": "RUB", "contact_email": None, "version": None}


@router.put("/preferences")
def save(settings: Settings, user=Depends(get_current_user)):
    uid = user["id"]
    name = (settings.display_name or "").strip() or None
    if name and any(category(c).startswith("C") for c in name):
        raise HTTPException(422, "Invalid name")
    with get_connection() as db, scoped(db, uid) as cur:
        if not cur.execute("SELECT 1 FROM pg_timezone_names WHERE name=%s", (settings.timezone,)).fetchone():
            raise HTTPException(422, "Invalid timezone")
        if settings.version is None:
            row = cur.execute("""INSERT INTO user_settings(user_id,display_name,timezone,base_currency,contact_email)
                                 VALUES (%s,%s,%s,coalesce(%s,'RUB'),%s) ON CONFLICT(user_id) DO NOTHING
                                 RETURNING display_name,timezone,base_currency,contact_email,updated_at AS version""",
                              (uid, name, settings.timezone, settings.base_currency, settings.contact_email)).fetchone()
        else:
            row = cur.execute("""UPDATE user_settings SET display_name=%s,timezone=%s,
                                 base_currency=coalesce(%s,base_currency),
                                 contact_email=CASE WHEN %s THEN %s ELSE contact_email END,
                                 updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond')
                                 WHERE user_id=%s AND updated_at=%s
                                 RETURNING display_name,timezone,base_currency,contact_email,updated_at AS version""",
                              (name, settings.timezone, settings.base_currency,
                               "contact_email" in settings.model_fields_set, settings.contact_email,
                               uid, settings.version)).fetchone()
        if not row:
            raise HTTPException(409, "Reload preferences")
        return row


def active(cur, uid):
    row = cur.execute("""
        SELECT r.request_id,r.created_at FROM request_receipts r
        WHERE r.user_id=%s AND r.action='privacy.request'
          AND NOT EXISTS (SELECT 1 FROM request_receipts c WHERE c.user_id=r.user_id
                          AND c.action='privacy.cancel' AND c.request_id=r.request_id)
        ORDER BY r.created_at DESC LIMIT 1
    """, (uid,)).fetchone()
    return {"pending": True, **row} if row else {"pending": False}


@router.get("/deletion-request")
def status(user=Depends(get_current_user)):
    with get_connection() as db, scoped(db, user["id"]) as cur:
        return active(cur, user["id"])


def record(uid, key, *, cancel):
    action = "privacy.cancel" if cancel else "privacy.request"
    with get_connection() as db, scoped(db, uid) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"privacy/{uid}",))
        current = active(cur, uid)
        if cancel:
            if current.get("request_id") != key:
                raise HTTPException(404, "Pending request not found")
        elif current["pending"]:
            if current["request_id"] == key:
                return current
            raise HTTPException(409, "Request already pending")
        if not cur.execute("""
            INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING resource_id
        """, (uid, action, key, sha256(action.encode()).digest(), uid)).fetchone():
            raise HTTPException(409, "Already processed")
        cur.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                       VALUES (%s,%s,%s,'allowed')""", (uid, action, key))
        return active(cur, uid)


@router.post("/deletion-request")
def request_review(payload: Confirm, key: Key, user=Depends(get_current_user)):
    if not payload.confirm:
        raise HTTPException(422, "Explicit confirmation required")
    return record(user["id"], key, cancel=False)


@router.post("/deletion-request/cancel")
def withdraw(payload: Cancel, user=Depends(get_current_user)):
    return record(user["id"], payload.request_id, cancel=True)
