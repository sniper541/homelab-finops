"""Enroll existing Keycloak profiles that already have a verified email."""

import os
from threading import BoundedSemaphore
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field

from app.administration import recent_mfa
from app.auth import verify_access_token
from app.database import get_connection
from app.link import PrivateRoute, web
from app.passwords import hash_password


class EnrollmentUnavailable(ValueError):
    """The existing session or profile cannot be used for enrollment."""


def enroll_from_keycloak(conn: Connection, claims: dict[str, Any], password: str) -> int:
    """Enroll an active profile from claims returned by verify_access_token."""
    if "act" in claims or claims.get("email_verified") is not True:
        raise EnrollmentUnavailable("Verified personal Web session required")

    actor = web(claims)
    email = claims.get("email")
    if not isinstance(email, str) or not email.isascii() or not email.isprintable():
        raise EnrollmentUnavailable("Verified email required")
    address = email.lower()
    local, sep, domain = address.partition("@")
    if not sep or not local or not domain or "@" in domain or " " in address or len(address) > 254:
        raise EnrollmentUnavailable("Verified email required")

    if len(password) < 15 or len(password.encode("utf-8")) > 1024:
        raise EnrollmentUnavailable("Password must have at least 15 characters and at most 1024 bytes")

    # Serialize enrollment with other changes to this profile. A repeated request
    # cannot replace an existing credential, even if it supplies a valid proof.
    profile = conn.execute(
        """
        SELECT id FROM public.users
        WHERE keycloak_sub = %s AND is_active
        FOR UPDATE
        """,
        (actor.identity,),
    ).fetchone()
    if not profile:
        raise EnrollmentUnavailable("Profile unavailable")
    user_id = profile[0]
    if conn.execute(
        "SELECT 1 FROM public.native_auth_credentials WHERE user_id = %s", (user_id,),
    ).fetchone():
        raise EnrollmentUnavailable("Profile unavailable")

    inserted = conn.execute(
        """
        INSERT INTO public.native_auth_credentials
            (user_id, email_normalized, email_verified_at, password_hash)
        VALUES (%s, %s, statement_timestamp(), %s)
        ON CONFLICT DO NOTHING
        """,
        (user_id, address, hash_password(password)),
    )
    if inserted.rowcount != 1:
        raise EnrollmentUnavailable("Profile unavailable")
    conn.execute(
        """
        INSERT INTO public.audit_events (actor_id, action, request_id, result)
        VALUES (%s, 'auth.native.enroll', %s, 'allowed')
        """,
        (user_id, uuid4()),
    )
    return user_id


NO_STORE = {"Cache-Control": "no-store"}
_enrollment_slot = BoundedSemaphore(1)


def enrollment_enabled():
    if os.getenv("FINOPS_NATIVE_ENROLLMENT") != "enabled":
        raise HTTPException(404, "Not found", headers=NO_STORE)


def migration_mfa_subject(claims: dict[str, Any]) -> str:
    """Bind security factor changes to a recent personal Web MFA session."""
    if "act" in claims or not recent_mfa(claims):
        raise HTTPException(403, "Fresh Web MFA required", headers=NO_STORE)
    try:
        return web(claims).identity
    except HTTPException as error:
        raise HTTPException(error.status_code, error.detail, headers=NO_STORE) from None


router = APIRouter(
    prefix="/auth/migration",
    dependencies=[Depends(enrollment_enabled)],
    route_class=PrivateRoute,
)


class EnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=15, max_length=1024, repr=False)


@router.post("/enroll", status_code=204)
def enroll(body: EnrollmentRequest, claims: dict[str, Any] = Depends(verify_access_token)):
    migration_mfa_subject(claims)
    # Argon2 uses substantial memory. Allow one enrollment per API process at a time.
    if not _enrollment_slot.acquire(blocking=False):
        raise HTTPException(429, "Try again", headers={**NO_STORE, "Retry-After": "1"})
    try:
        with get_connection() as conn:
            enroll_from_keycloak(conn, claims, body.password)
    except EnrollmentUnavailable:
        raise HTTPException(409, "Enrollment unavailable", headers=NO_STORE) from None
    except HTTPException as error:
        raise HTTPException(error.status_code, error.detail, {**(error.headers or {}), **NO_STORE}) from None
    finally:
        _enrollment_slot.release()
    return Response(status_code=204, headers=NO_STORE)
