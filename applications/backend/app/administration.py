"""Private administrative counters. No provisioning, impersonation or ledger access."""
import json
from math import isfinite
import os
from hashlib import sha256
from urllib.parse import urlencode
from urllib.request import urlopen
from hmac import compare_digest
from pathlib import Path
from time import time
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.auth import KEYCLOAK_AUDIENCE, KEYCLOAK_ISSUER, get_current_user, verify_browser_access
from app.database import get_connection

router = APIRouter(prefix="/admin", tags=["Administration"])
OWNER_PIN = Path(os.environ.get("OWNER_PIN_FILE", "/vault/secrets/finops-owner.sha256"))
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://monitoring-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090")


def pair_code(sub, telegram_id):
    return sha256(f"finops-owner-v1|{KEYCLOAK_ISSUER}|{sub}|{telegram_id}".encode()).hexdigest()


def recent_password(claims):
    methods = claims.get("amr")
    when = claims.get("auth_time")
    return (isinstance(methods, list) and "pwd" in methods
            and type(when) is int and 0 <= time()-when <= 300)


def recent_mfa(claims):
    return recent_password(claims) and claims.get("acr") == "2" and "otp" in claims["amr"]


def admin_password_only_enabled():
    return os.getenv("FINOPS_ADMIN_PASSWORD_ONLY") == "enabled"


def recent_admin_login(claims):
    if admin_password_only_enabled():
        return recent_password(claims)
    return recent_mfa(claims)


def admin_identity(claims=Depends(verify_browser_access), user=Depends(get_current_user)):
    if "native_user_id" not in claims:
        return claims
    if claims["native_user_id"] != user["id"] or not user["keycloak_sub"]:
        raise HTTPException(403, "Linked profile required")
    return {**claims, "sub": str(user["keycloak_sub"])}


def has_owner_role(claims, user):
    if "native_user_id" in claims:
        if claims["native_user_id"] != user["id"]:
            return False
        try:
            binding = OWNER_PIN.with_name("native-owner.sha256").read_bytes().strip()
        except OSError:
            return False
        expected = sha256(f"finops-role-owner-v1|{user['id']}|{user['keycloak_sub']}".encode())
        return compare_digest(binding, expected.hexdigest().encode())
    access = claims.get("resource_access")
    client = access.get(KEYCLOAK_AUDIENCE) if isinstance(access, dict) else None
    roles = client.get("roles") if isinstance(client, dict) else None
    return isinstance(roles, list) and "finops-owner" in roles and "telegram-bot" not in roles


@router.get("/session-check")
def session_check(response: Response, claims=Depends(admin_identity), user=Depends(get_current_user)):
    if claims.get("azp") != "finops-web" or "act" in claims or not user["telegram_id"]:
        raise HTTPException(403,"Linked web session required")
    response.headers["Cache-Control"] = "private, no-store"
    result = {"recent_mfa": recent_mfa(claims)}
    if admin_password_only_enabled():
        result.update(code_required=False, recent_password=recent_password(claims))
    if "native_user_id" in claims:
        result["owner"] = may_read_owner_admin(claims, user)
    return result


def may_read_owner_admin(claims, user):
    if (claims.get("azp") != "finops-web" or claims.get("sub") != str(user["keycloak_sub"])
            or not user["telegram_id"] or "act" in claims):
        return False
    if not recent_admin_login(claims) or not has_owner_role(claims, user):
        return False
    try:
        approved = OWNER_PIN.read_bytes().strip()
    except OSError:
        return False
    return compare_digest(approved, pair_code(claims["sub"],user["telegram_id"]).encode())


def prometheus_value(query):
    url = f"{PROMETHEUS_URL}/api/v1/query?{urlencode({'query': query})}"
    try:
        with urlopen(url, timeout=1.0) as response:
            payload = json.load(response)
        if payload.get("status") != "success":
            return None
        result = payload["data"]["result"]
        if len(result) != 1:
            return None
        return float(result[0]["value"][1])
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return None


def integration_state(value):
    if value is None:
        return "unknown"
    return "healthy" if value >= 1 else "down"


@router.get("/status")
def status(response: Response, claims=Depends(admin_identity), user=Depends(get_current_user)):
    deny = HTTPException(403, "Access denied", headers={"Cache-Control": "private, no-store"})
    if not may_read_owner_admin(claims, user):
        raise deny
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as db:
        db.execute("SET LOCAL statement_timeout = '3s'")
        row = db.execute("""SELECT id FROM users WHERE id=%s AND keycloak_sub=%s
                            AND telegram_id=%s AND is_active FOR SHARE""",
                         (user["id"], claims["sub"], user["telegram_id"])).fetchone()
        if not row:
            raise deny
        db.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                      VALUES (%s,'admin.status',%s,'allowed')""", (user["id"], uuid4()))
    api_replicas = prometheus_value(
        'sum(kube_deployment_status_replicas_available{namespace="finops",deployment="finops-api"})')
    bot_replicas = prometheus_value(
        'sum(kube_deployment_status_replicas_available{namespace="finops",deployment="finops-bot"})')
    postgres_up = prometheus_value("min(pg_up)")
    api_errors = prometheus_value(
        'sum(increase(finops_http_requests_total{status=~"5.."}[5m])) or vector(0)')
    bot_activity = prometheus_value(
        "sum(increase(finops_bot_authenticated_api_requests_total[5m]))")
    if bot_activity is not None and (not isfinite(bot_activity) or bot_activity < 0):
        bot_activity = None
    values = (api_replicas, bot_replicas, postgres_up, api_errors, bot_activity)
    return {
        "monitoring": "available" if all(value is not None for value in values) else "partial",
        "api": integration_state(api_replicas),
        "telegram_bot": integration_state(bot_replicas),
        "telegram_bot_requests_5m": None if bot_activity is None else round(bot_activity),
        "postgresql": integration_state(postgres_up),
        "api_5xx_5m": None if api_errors is None else round(api_errors, 2),
    }


@router.get("/summary")
def summary(response: Response, claims=Depends(admin_identity), user=Depends(get_current_user)):
    deny = HTTPException(403,"Access denied",headers={"Cache-Control":"private, no-store"})
    if not may_read_owner_admin(claims,user):
        raise deny
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as db:
        db.execute("SET LOCAL statement_timeout = '3s'")
        # A concurrent unlink or deactivation must invalidate the initial check.
        row = db.execute("""SELECT id FROM users WHERE id=%s AND keycloak_sub=%s
                            AND telegram_id=%s AND is_active FOR SHARE""",
                         (user["id"],claims["sub"],user["telegram_id"])).fetchone()
        if not row:
            raise deny
        # Deploy this compatibility path before enabling legacy ledger RLS.
        if db.execute("SELECT to_regprocedure('public.finops_active_entry_count()') IS NOT NULL").fetchone()[0]:
            entries = db.execute("SELECT public.finops_active_entry_count()").fetchone()[0]
        else:
            entries = db.execute("SELECT count(*) FROM transactions WHERE deleted_at IS NULL").fetchone()[0]
        total, enabled, recent, dau, wau, mau = db.execute("""
            SELECT count(*),count(*) FILTER(WHERE is_active),
                   count(*) FILTER(WHERE created_at >= now()-interval '7 days'),
                   count(*) FILTER(WHERE is_active AND last_activity_at >= now()-interval '1 day'),
                   count(*) FILTER(WHERE is_active AND last_activity_at >= now()-interval '7 days'),
                   count(*) FILTER(WHERE is_active AND last_activity_at >= now()-interval '30 days')
            FROM users""").fetchone()
        days = db.execute("""
            SELECT (created_at AT TIME ZONE 'UTC')::date AS day,count(*)
            FROM users WHERE created_at >= ((now() AT TIME ZONE 'UTC')::date-29)::timestamp AT TIME ZONE 'UTC'
            GROUP BY day ORDER BY day""").fetchall()
        db.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                      VALUES (%s,'admin.summary',%s,'allowed')""",(user["id"],uuid4()))
    return dict(users=total, enabled=enabled, new_7d=recent, transactions=entries,
                dau=dau, wau=wau, mau=mau,
                registrations_utc=[dict(day=day,count=n) for day,n in days])

@router.get("/audit")
def audit_log(response: Response, limit: int = Query(default=50, ge=1, le=100),
              before_id: int | None = Query(default=None, ge=1),
              claims=Depends(admin_identity), user=Depends(get_current_user)):
    deny = HTTPException(403, "Access denied", headers={"Cache-Control": "private, no-store"})
    if not may_read_owner_admin(claims, user):
        raise deny
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as db:
        db.execute("SET LOCAL statement_timeout = '3s'")
        row = db.execute("""SELECT id FROM users WHERE id=%s AND keycloak_sub=%s
                            AND telegram_id=%s AND is_active FOR SHARE""",
                         (user["id"], claims["sub"], user["telegram_id"])).fetchone()
        if not row:
            raise deny
        events = db.execute("""SELECT id, actor_id, action, occurred_at, result
                               FROM audit_events WHERE (%s::bigint IS NULL OR id < %s::bigint)
                               ORDER BY id DESC LIMIT %s""",
                            (before_id, before_id, limit + 1)).fetchall()
        has_more = len(events) > limit
        events = events[:limit]
        db.execute("""INSERT INTO audit_events(actor_id,action,request_id,result)
                      VALUES (%s,'admin.audit',%s,'allowed')""", (user["id"], uuid4()))
    return {"items": [dict(event_id=e[0], actor_id=e[1], action=e[2],
                           occurred_at=e[3], result=e[4]) for e in events],
            "limit": limit, "before_id": before_id,
            "next_before_id": events[-1][0] if has_more and events else None,
            "has_more": has_more}

@router.get("/pair")
def pair(response: Response, claims=Depends(admin_identity), user=Depends(get_current_user)):
    if claims.get("azp") != "finops-web" or not user["telegram_id"] or "act" in claims:
        raise HTTPException(403,"Linked web session required")
    response.headers["Cache-Control"] = "private, no-store"
    return {"code":pair_code(claims["sub"],user["telegram_id"])}
