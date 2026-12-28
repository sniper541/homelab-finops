"""HTTP limits run before route handling, including for streamed input."""
import asyncio

import pytest

from app import request_limits

pytestmark = pytest.mark.anyio
MAX_BYTES = 1024 * 1024
ORIGIN = "https://app.sniper541.com"


async def test_declared_oversize_preserves_cors(client):
    response = await client.post("/imports/csv/preview", content=b"x" * (MAX_BYTES + 1),
                                 headers={"Origin": ORIGIN})
    assert response.status_code == 413
    assert response.json() == {"detail": "Request body too large"}
    assert response.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.parametrize(("extra", "status"), [(0, 404), (1, 413)])
async def test_streamed_body_size(client, extra, status):
    async def body():
        yield b"x" * (MAX_BYTES // 2)
        yield b"x" * (MAX_BYTES // 2 + extra)

    response = await client.post("/unmatched", content=body())
    assert response.status_code == status


async def test_body_read_deadline(client, monkeypatch):
    monkeypatch.setattr(request_limits, "BODY_READ_TIMEOUT", 0)

    async def body():
        yield b"first chunk"
        await asyncio.sleep(0)
        yield b"second chunk"

    response = await client.post("/unmatched", content=body(), headers={"Origin": ORIGIN})
    assert response.status_code == 408
    assert response.headers["access-control-allow-origin"] == ORIGIN
