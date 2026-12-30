"""Metrics and structured events that never include Telegram update contents."""

import json
from contextlib import contextmanager

from prometheus_client import Counter, Histogram, start_http_server

UPDATES = Counter("finops_bot_updates_total", "Telegram updates accepted by the poller")
RATE_LIMITED = Counter("finops_bot_rate_limited_total", "Telegram updates rejected by the flood guard")
FAILURES = Counter("finops_bot_processing_failures_total", "Telegram bot failures", ["stage"])
REMINDERS = Counter("finops_bot_reminder_total", "Subscription reminder processing outcomes", ["result"])
REMINDER_DURATION = Histogram(
    "finops_bot_reminder_delivery_duration_seconds", "Time from receiving a claim to recording its delivery",
    buckets=(.1, .25, .5, 1, 2.5, 5, 10, 30, 60),
)
for stage in ("handler", "poll"):
    FAILURES.labels(stage)
for result in ("claim_failed", "send_failed", "receipt_failed", "sent"):
    REMINDERS.labels(result)


def event(name, **fields):
    print(json.dumps({"event": name, **fields}), flush=True)


@contextmanager
def serve_metrics(port):
    if not port:
        yield
        return
    server, thread = start_http_server(int(port), addr="0.0.0.0")
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
