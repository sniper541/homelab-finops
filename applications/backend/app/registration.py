"""Serialize new Telegram profile admission across API replicas."""
import os

from fastapi import HTTPException
from psycopg.errors import QueryCanceled

from app.metrics import REGISTRATION_REJECTIONS

REGISTRATIONS_PER_HOUR = int(os.getenv("TELEGRAM_REGISTRATIONS_PER_HOUR", "20"))
if not 1 <= REGISTRATIONS_PER_HOUR <= 500:
    raise ValueError("TELEGRAM_REGISTRATIONS_PER_HOUR must be between 1 and 500")


def admit_telegram_profile(cursor, telegram_id: int) -> None:
    try:
        cursor.execute("SET LOCAL statement_timeout = '2s'")
        existing = cursor.execute(
            "SELECT is_active FROM users WHERE telegram_id=%s", (telegram_id,)
        ).fetchone()
        if existing is not None:
            if not existing[0]:
                raise HTTPException(403, "User is inactive")
            return

        policy = cursor.execute(
            "SELECT registration FROM profile_controls WHERE singleton FOR SHARE"
        ).fetchone()
        if not policy or not policy[0]:
            raise HTTPException(403, "Registration closed")

        acquired = cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended('finops:telegram-registration', 0))"
        ).fetchone()[0]
        if not acquired:
            REGISTRATION_REJECTIONS.labels("busy").inc()
            raise HTTPException(429, "Registration busy", headers={"Retry-After": "2"})

        # A concurrent replay can become an existing profile while this request starts.
        if cursor.execute("SELECT id FROM users WHERE telegram_id=%s", (telegram_id,)).fetchone():
            return

        recent = cursor.execute("""
            SELECT count(*) FROM (
                SELECT 1 FROM users
                WHERE telegram_id IS NOT NULL AND created_at >= statement_timestamp() - interval '1 hour'
                LIMIT %s
            ) AS new_profiles
        """, (REGISTRATIONS_PER_HOUR,)).fetchone()[0]
        if recent >= REGISTRATIONS_PER_HOUR:
            REGISTRATION_REJECTIONS.labels("hourly").inc()
            raise HTTPException(429, "Registration limit reached", headers={"Retry-After": "60"})
    except QueryCanceled:
        REGISTRATION_REJECTIONS.labels("timeout").inc()
        raise HTTPException(503, "Registration temporarily unavailable",
                            headers={"Retry-After": "2"}) from None
