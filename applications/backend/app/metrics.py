"""Bounded HTTP labels; no URLs, user IDs, query strings or payloads are exported."""
import os
import time
from contextlib import asynccontextmanager

from prometheus_client import Counter, Gauge, Histogram, start_http_server

from app.database import close_pool, open_pool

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


@asynccontextmanager
async def metrics_lifespan(app):
    # One uvicorn process per pod. A multi-worker deployment needs multiprocess collectors.
    server = thread = None
    if os.getenv("METRICS_PORT"):
        server, thread = start_http_server(int(os.environ["METRICS_PORT"]), addr="0.0.0.0")
    try:
        pool = open_pool()
        for stat in ("pool_size", "pool_available", "requests_waiting", "pool_max"):
            POOL.labels(stat).set_function(lambda key=stat: pool.get_stats().get(key, 0))
        yield
    finally:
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
        status = 500
        started = time.perf_counter()
        INFLIGHT.inc()

        async def observed_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, observed_send)
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            REQUESTS.labels(method, route, str(status)).inc()
            DURATION.labels(method, route).observe(time.perf_counter() - started)
            INFLIGHT.dec()
