import asyncio
import json
from uuid import UUID
from types import SimpleNamespace

import pytest
from prometheus_client import REGISTRY
from app import metrics
from app.database import DatabaseUnavailable
from app.metrics import HTTPMetrics



@pytest.fixture(autouse=True)
def unavailable_backup_database(monkeypatch):
    def unavailable():
        raise DatabaseUnavailable()

    monkeypatch.setattr(metrics, "get_connection", unavailable)


def test_route_labels_and_inflight_cleanup(caplog):
    caplog.set_level("INFO", logger="uvicorn.error.finops.http")
    async def app(scope, receive, send):
        assert REGISTRY.get_sample_value('finops_http_requests_in_flight') == 1
        scope['route'] = SimpleNamespace(path='/transactions/{id}')
        await send({'type': 'http.response.start', 'status': 404})
        await send({'type': 'http.response.body', 'body': b''})
    messages = []
    async def send(message): messages.append(message)
    async def receive(): return {'type': 'http.request', 'body': b''}
    labels = {'method': 'GET', 'route': '/transactions/{id}', 'status': '404'}
    before = REGISTRY.get_sample_value('finops_http_requests_total', labels) or 0
    scope = {
        "type": "http", "method": "GET", "path": "/transactions/private-value",
        "headers": [(b"x-request-id", b"untrusted-id")], "query_string": b"private-query",
    }
    asyncio.run(HTTPMetrics(app)(scope, receive, send))
    assert REGISTRY.get_sample_value('finops_http_requests_total', labels) == before + 1
    assert REGISTRY.get_sample_value('finops_http_requests_in_flight') == 0
    assert messages[0]['status'] == 404
    request_id = dict(messages[0]["headers"])[b"x-request-id"].decode()
    assert UUID(request_id).version == 4
    record = json.loads(caplog.records[-1].getMessage())
    assert record["request_id"] == request_id
    assert record["route"] == "/transactions/{id}"
    assert record["status"] == 404
    assert set(record) == {"event", "request_id", "method", "route", "status", "duration_ms"}


def test_unhandled_error_is_counted_without_leaking_path():
    async def app(scope, receive, send): raise RuntimeError('test')
    labels = {'method': 'OTHER', 'route': 'unmatched', 'status': '500'}
    before = REGISTRY.get_sample_value('finops_http_requests_total', labels) or 0
    with pytest.raises(RuntimeError):
        asyncio.run(HTTPMetrics(app)({'type': 'http', 'method': 'CUSTOM-UNBOUNDED', 'path': '/private'}, None, None))
    assert REGISTRY.get_sample_value('finops_http_requests_total', labels) == before + 1
    assert REGISTRY.get_sample_value('finops_http_requests_in_flight') == 0
