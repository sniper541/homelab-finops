"""Bounded HTTP labels; no URLs, user IDs, query strings or payloads are exported."""
import asyncio
import json
import os
import time
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

import psycopg
from prometheus_client import REGISTRY, Counter, Gauge, Histogram, start_http_server
from prometheus_client.core import GaugeMetricFamily

from app.currencies import rate_cache
from app.database import DatabaseUnavailable, close_pool, get_connection, open_pool

POOL = Gauge("finops_db_pool", "Pool size, available connections and waiting requests", ["stat"])
BOT_API_REQUESTS = Counter("finops_bot_authenticated_api_requests_total",
                           "Requests authenticated with the Telegram bot service identity")

REGISTRATION_REJECTIONS = Counter(
    "finops_telegram_registration_rejections_total", "Telegram profile admission rejections", ["reason"]
)
for reason in ("busy", "hourly", "timeout"):
    REGISTRATION_REJECTIONS.labels(reason)

REQUESTS = Counter("finops_http_requests_total", "Completed API requests", ["method", "route", "status"])
DURATION = Histogram("finops_http_request_duration_seconds", "API response duration", ["method", "route"],
                     buckets=(.01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))
INFLIGHT = Gauge("finops_http_requests_in_flight", "Currently executing API requests")


class BackupCheckCollector:
    def describe(self):
        yield GaugeMetricFamily("finops_backup_checked_timestamp_seconds", "Time of the last external backup check")
        yield GaugeMetricFamily("finops_backup_restored", "Whether the last external backup check succeeded")

    def collect(self):
        try:
            with get_connection() as conn:
                check = conn.execute("""
                    SELECT extract(epoch FROM checked_at), restored FROM public.backup_checks
                    ORDER BY checked_at DESC LIMIT 1
                """).fetchone()
        except (DatabaseUnavailable, psycopg.Error):
            return
        if check is not None:
            timestamp, success = self.describe()
            timestamp.add_metric([], float(check[0]))
            success.add_metric([], int(check[1]))
            yield timestamp
            yield success


class ProfileCollector:
    def describe(self):
        yield GaugeMetricFamily("finops_profiles_registered", "Registered FinOps profiles")
        yield GaugeMetricFamily("finops_profiles_registered_last_day", "Profiles registered in the last 24 hours")
        yield GaugeMetricFamily("finops_profiles_with_active_session", "Distinct profiles with a valid Web or Mini App session")

    def collect(self):
        try:
            with get_connection() as conn:
                registrations, recent = conn.execute("""
                    SELECT count(*), count(*) FILTER (WHERE created_at >= now() - interval '24 hours')
                    FROM public.users
                """).fetchone()
                active, = conn.execute("""
                    SELECT count(*) FROM (
                        SELECT s.user_id FROM public.native_auth_sessions s
                        JOIN public.users u ON u.id = s.user_id AND u.is_active
                        WHERE s.revoked_at IS NULL AND s.expires_at > now()
                        UNION
                        SELECT s.user_id FROM public.miniapp_sessions s
                        JOIN public.users u ON u.id = s.user_id AND u.is_active AND u.telegram_id = s.telegram_id
                        WHERE s.revoked_at IS NULL AND s.expires_at > now()
                    ) sessions
                """).fetchone()
        except (DatabaseUnavailable, psycopg.Error):
            return
        for metric, value in zip(self.describe(), (registrations, recent, active)):
            metric.add_metric([], value)
            yield metric


class ReminderHealthCollector:
    def describe(self):
        yield GaugeMetricFamily("finops_reminders_duplicate_guarded", "Due reminders protected by an existing claim")
        yield GaugeMetricFamily("finops_reminders_oldest_unconfirmed_seconds", "Age of oldest unconfirmed active claim")
        yield GaugeMetricFamily("finops_reminders_oldest_unclaimed_seconds", "Delay of oldest eligible unclaimed reminder")

    def collect(self):
        try:
            with get_connection() as conn:
                health = conn.execute("SELECT * FROM public.finops_recurring_reminder_health()").fetchone()
        except (DatabaseUnavailable, psycopg.Error):
            return
        for metric, value in zip(self.describe(), health):
            metric.add_metric([], max(value, 0))
            yield metric


REGISTRY.register(BackupCheckCollector())
REGISTRY.register(ProfileCollector())
REGISTRY.register(ReminderHealthCollector())


async def refresh_fx_for_metrics():
    while True:
        await asyncio.to_thread(rate_cache.get)
        await asyncio.sleep(300)


@asynccontextmanager
async def metrics_lifespan(app):
    # One uvicorn process per pod. A multi-worker deployment needs multiprocess collectors.
    server = thread = fx_refresh = None
    if os.getenv("METRICS_PORT"):
        server, thread = start_http_server(int(os.environ["METRICS_PORT"]), addr="0.0.0.0")
    try:
        pool = open_pool()
        for stat in ("pool_size", "pool_available", "requests_waiting", "pool_max"):
            POOL.labels(stat).set_function(lambda key=stat: pool.get_stats().get(key, 0))
        if server:
            fx_refresh = asyncio.create_task(refresh_fx_for_metrics())
        yield
    finally:
        if fx_refresh is not None:
            fx_refresh.cancel()
            with suppress(asyncio.CancelledError):
                await fx_refresh
        close_pool()
        if server:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class HTTPMetrics:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") in ("/health/live", "/health/ready"):
            return await self.app(scope, receive, send)
        method = scope["method"] if scope["method"] in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"} else "OTHER"
        request_id = uuid4().hex
        status = 500
        started = time.perf_counter()
        INFLIGHT.inc()

        async def observed_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [*message.get("headers", ()),
                                                  (b"x-request-id", request_id.encode("ascii"))]}
            await send(message)

        try:
            await self.app(scope, receive, observed_send)
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            REQUESTS.labels(method, route, str(status)).inc()
            elapsed = time.perf_counter() - started
            DURATION.labels(method, route).observe(elapsed)
            INFLIGHT.dec()
            print(json.dumps({
                "event": "http_request",
                "request_id": request_id,
                "method": method,
                "route": route,
                "status": status,
                "duration_ms": round(elapsed * 1000, 2),
            }), flush=True)
