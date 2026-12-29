"""Profile access only. No Keycloak administration or ledger access."""
from hashlib import sha256
from secrets import token_urlsafe
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app import administration as admin
from app.auth import get_current_user, verify_access_token
from app.database import get_connection
from app.link import PrivateRoute

router = APIRouter(route_class=PrivateRoute)
DENIED = "Access denied"


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1, le=2**63-1)
    action: Literal["block", "unblock", "admin", "support", "user", "open", "close", "publish", "withdraw"]
    target: int | None = Field(default=None, ge=1, le=2**63-1)
    message: str = Field(default="", max_length=500)
    proof: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{32}$", repr=False)


def operator(response: Response, claims=Depends(verify_access_token), user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    sid = claims.get("sid")
    if (claims.get("azp") != "finops-web" or "act" in claims or not admin.recent_admin_login(claims)
            or not isinstance(sid, str) or not sid or not user["telegram_id"]
            or claims.get("sub") != str(user["keycloak_sub"])):
        raise HTTPException(403, DENIED)
    return claims, user


def approved_pin():
    try:
        pin = admin.OWNER_PIN.read_text().strip()
    except (OSError, UnicodeError):
        raise HTTPException(403, DENIED) from None
    if len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
        raise HTTPException(403, DENIED)
    return pin


def authorize(db, actor, write=False):
    claims, user = actor
    db.execute("SET LOCAL statement_timeout='3s'")
    lock = " FOR UPDATE" if write else " FOR SHARE"
    state = db.execute("SELECT registration,announcement,version FROM profile_controls WHERE singleton" + lock).fetchone()
    row = db.execute("""SELECT id FROM users WHERE id=%s AND keycloak_sub=%s
                        AND telegram_id=%s AND is_active FOR SHARE""",
                     (user["id"], claims["sub"], user["telegram_id"])).fetchone()
    if not row or not state or not admin.recent_admin_login(claims):
        raise HTTPException(403, DENIED)
    if admin.may_read_owner_admin(claims, user):
        return "owner", state
    staff = db.execute("SELECT designation FROM staff_roles WHERE profile=%s", (row[0],)).fetchone()
    if not staff:
        raise HTTPException(403, DENIED)
    return staff[0], state


def audit(db, actor, action):
    db.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                  VALUES (%s,%s,%s,'allowed')""", (actor[1]["id"], "controls." + action, uuid4()))


@router.get("/announcement")
def announcement(response: Response, user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as db:
        return {"message": db.execute("SELECT announcement FROM profile_controls WHERE singleton").fetchone()[0]}


@router.get("/admin/controls")
def panel(after: int = Query(0, ge=0, le=2**63-1), profile: int | None = Query(None, ge=1, le=2**63-1),
          actor=Depends(operator)):
    with get_connection() as db:
        role, (registration, message, version) = authorize(db, actor)
        result = dict(role=role, version=version, profiles=[])
        if role != "support" or profile:
            pin = approved_pin()
            rows = db.execute("""
                SELECT u.id,u.is_active,coalesce(s.designation,'user'),u.id=%s,
                       u.telegram_id,u.keycloak_sub
                FROM users u LEFT JOIN staff_roles s ON s.profile=u.id
                WHERE u.id>%s AND (%s::bigint IS NULL OR u.id=%s)
                ORDER BY u.id LIMIT 21""", (actor[1]["id"], after, profile, profile)).fetchall()
            result["profiles"] = [dict(id=i, active=a, role="owner" if pin == admin.pair_code(str(sub),tid) else r,
                                       self=own, linked=bool(tid and sub))
                                  for i,a,r,own,tid,sub in rows[:20]]
            result["more"] = len(rows)>20
        if role == "owner":
            backup = db.execute("SELECT checked_at,restored FROM backup_checks ORDER BY checked_at DESC LIMIT 1").fetchone()
            result.update(registration=registration, message=message,
                          backup=dict(checked=backup[0], restored=backup[1]) if backup else None)
        audit(db, actor, "read")
        return result


@router.post("/admin/controls")
def change(data: Change, actor=Depends(operator)):
    claims, user = actor
    with get_connection() as db:
        role, state = authorize(db, actor, True)
        action, target = data.action, data.target
        toggle = action in ("block", "unblock")
        personal = toggle or action in ("admin", "support", "user")
        if role != "owner" and not (role == "admin" and toggle):
            raise HTTPException(403, DENIED)
        if state[2] != data.version:
            raise HTTPException(409, "Refresh controls")
        if personal != (target is not None) or (action == "publish") != bool(data.message.strip()):
            raise HTTPException(422, "Invalid action")
        if personal:
            row = db.execute("""SELECT u.keycloak_sub,u.telegram_id,u.is_active,s.designation
                                FROM users u LEFT JOIN staff_roles s ON u.id=s.profile
                                WHERE u.id=%s FOR UPDATE OF u""", (target,)).fetchone()
            if not row or target == user["id"] or (role=="admin" and row[3]):
                raise HTTPException(403, DENIED)
            if approved_pin() == admin.pair_code(str(row[0]),row[1]):
                raise HTTPException(403, DENIED)
            if toggle and row[2] == (action=="unblock"):
                raise HTTPException(409, "Refresh controls")
            if action in ("admin","support") and not all(row[:3]):
                raise HTTPException(409, "Active linked profile required")
        proof = data.proof or token_urlsafe(24)
        digest = sha256((proof + "|" + claims["sid"] + "|" +
                         data.model_dump_json(exclude={"proof"})).encode()).digest()
        if not data.proof:
            db.execute("""INSERT INTO control_proofs(actor,digest,expires)
                          VALUES (%s,%s,clock_timestamp()+interval '60 seconds')
                          ON CONFLICT(actor) DO UPDATE SET digest=excluded.digest,expires=excluded.expires""",
                       (user["id"],digest))
            audit(db, actor, "prepare." + action)
            return {"proof": proof}
        if not db.execute("""DELETE FROM control_proofs WHERE actor=%s AND digest=%s
                             AND expires>clock_timestamp() RETURNING actor""", (user["id"],digest)).fetchone():
            raise HTTPException(409, "Confirmation expired")
        if toggle:
            db.execute("UPDATE users SET is_active=%s WHERE id=%s", (action=="unblock",target))
        elif personal:
            db.execute("DELETE FROM staff_roles WHERE profile=%s", (target,))
            if action!="user":
                db.execute("INSERT INTO staff_roles(profile,designation) VALUES (%s,%s)", (target,action))
        elif action in ("open","close"):
            db.execute("UPDATE profile_controls SET registration=%s", (action=="open",))
        else:
            db.execute("UPDATE profile_controls SET announcement=%s", (data.message.strip(),))
        db.execute("UPDATE profile_controls SET version=version+1")
        audit(db, actor, action)
        return {"applied": True}
