"""Owner starts and finishes. Never create or merge financial profiles."""
import os
import secrets
import time
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, Field

from app.auth import bot_telegram_id, verify_browser_access
from app.database import get_connection


def enabled(response: Response):
    response.headers["Cache-Control"] = "no-store"
    if os.getenv("FINOPS_LINKING") != "enabled":
        raise HTTPException(404, "Not found")


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def private(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # Validation details can reflect the submitted proof.
                raise HTTPException(422, "Invalid request", headers={"Cache-Control": "no-store"}) from None
        return private


router = APIRouter(dependencies=[Depends(enabled)], route_class=PrivateRoute)


def reject():
    raise HTTPException(409, "Link unavailable", headers={"Cache-Control": "no-store"})


class Proof(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$", repr=False)


def digest(value):
    return sha256(value.encode("ascii")).digest()


@dataclass(frozen=True)
class Actor:
    channel: str
    identity: str
    binding: bytes

    def profile(self, db):
        if self.channel == "web":
            return db.execute("SELECT id, telegram_id, is_active FROM users WHERE keycloak_sub=%s FOR UPDATE",
                              (self.identity,)).fetchone()
        return db.execute("SELECT id, keycloak_sub, is_active FROM users WHERE telegram_id=%s FOR UPDATE",
                          (int(self.identity),)).fetchone()

    def owner(self, db):
        row = self.profile(db)
        if not row or row[1] is not None or not row[2]:
            reject()
        return row[0]


def web(payload=Depends(verify_browser_access)):
    auth_time = payload.get("auth_time")
    sid = payload.get("sid")
    if (payload.get("azp") != "finops-web" or type(auth_time) is not int
            or not 0 <= time.time() - auth_time <= 300 or not isinstance(sid, str)
            or not sid or not sid.isascii() or len(sid) > 256):
        raise HTTPException(403, "Fresh Web session required")
    subject = payload.get("sub")
    if "native_user_id" in payload:
        with get_connection() as db:
            row = db.execute("SELECT keycloak_sub FROM users WHERE id=%s AND is_active",
                             (payload["native_user_id"],)).fetchone()
        if not row or not row[0]:
            raise HTTPException(403, "Linked profile required")
        subject = str(row[0])
    sub = str(UUID(subject))
    if sub != subject:
        raise HTTPException(403, "Invalid Web subject")
    return Actor("web", sub, digest(sub + ":" + sid))


def bot(tid=Depends(bot_telegram_id)):
    if tid >= 2**52:
        raise HTTPException(403, "Invalid Telegram identity")
    return Actor("bot", str(tid), digest(str(tid)))


def audit(db, owner, action):
    db.execute("""INSERT INTO audit_events(actor_id, action, request_id, result)
                  VALUES (%s,%s,%s,'allowed')""", (owner, "link." + action, uuid4()))


def start(actor):
    code = secrets.token_urlsafe(24)
    with get_connection() as db:
        owner = actor.owner(db)
        db.execute("""DELETE FROM identity_link_proofs WHERE owner_id IN
                      (SELECT owner_id FROM identity_link_proofs WHERE expires_at <= clock_timestamp()
                       ORDER BY expires_at LIMIT 100 FOR UPDATE SKIP LOCKED)""")
        row = db.execute("""
            INSERT INTO identity_link_proofs(owner_id,origin,binding,digest)
            VALUES (%s,%s,%s,%s)
            ON CONFLICT(owner_id) DO NOTHING RETURNING owner_id
        """, (owner, actor.channel, actor.binding, digest(code))).fetchone()
        if not row:
            reject()
        audit(db, owner, "start")
    return {"code": code}


def accept(actor, proof):
    code = secrets.token_urlsafe(24)
    with get_connection() as db:
        if actor.profile(db):
            reject()
        row = db.execute("""
            UPDATE identity_link_proofs SET candidate=%s,digest=%s
            WHERE digest=%s AND origin<>%s AND NOT cancelled AND candidate IS NULL AND expires_at>clock_timestamp()
            RETURNING owner_id
        """, (actor.identity, digest(code), digest(proof.code), actor.channel)).fetchone()
        if not row:
            reject()
        audit(db, row[0], "accept")
    return {"code": code}


def confirm(actor, proof):
    try:
        with get_connection() as db:
            owner = actor.owner(db)
            row = db.execute("""
                DELETE FROM identity_link_proofs WHERE owner_id=%s AND origin=%s AND binding=%s
                AND digest=%s AND candidate IS NOT NULL AND expires_at>clock_timestamp()
                RETURNING candidate
            """, (owner, actor.channel, actor.binding, digest(proof.code))).fetchone()
            if not row:
                reject()
            if actor.channel == "web":
                db.execute("UPDATE users SET telegram_id=%s, updated_at=now() WHERE id=%s", (int(row[0]), owner))
            else:
                db.execute("UPDATE users SET keycloak_sub=%s, updated_at=now() WHERE id=%s", (row[0], owner))
            audit(db, owner, "confirm")
    except UniqueViolation:
        reject()
    return {"linked": True}


def cancel(actor):
    with get_connection() as db:
        owner = actor.owner(db)
        # Leave a short tombstone to prevent cancel/start loops.
        cancelled = db.execute("""
            UPDATE identity_link_proofs
            SET digest=%s, candidate=NULL, binding=%s, cancelled=true, expires_at=least(expires_at,clock_timestamp()+interval '15 seconds')
            WHERE owner_id=%s AND origin=%s AND binding=%s AND expires_at>clock_timestamp()
            RETURNING owner_id
        """, (secrets.token_bytes(32), secrets.token_bytes(32), owner, actor.channel, actor.binding)).fetchone()
        if cancelled:
            audit(db, owner, "cancel")
    return {"linked": False}


def routes(prefix, dependency):
    @router.post(prefix + "/start")
    def begin(actor=Depends(dependency)):
        return start(actor)

    @router.post(prefix + "/accept")
    def respond(proof: Proof, actor=Depends(dependency)):
        return accept(actor, proof)

    @router.post(prefix + "/confirm")
    def finish(proof: Proof, actor=Depends(dependency)):
        return confirm(actor, proof)

    @router.post(prefix + "/cancel")
    def abort(actor=Depends(dependency)):
        return cancel(actor)


routes("/link", web)
routes("/bot/link", bot)
