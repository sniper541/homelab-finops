"""Service credentials for the trusted Telegram polling service."""
import asyncio
import os
import time
from pathlib import Path

import httpx

_token = None
_expires = 0.0
_lock = asyncio.Lock()


async def access_token():
    global _token, _expires
    async with _lock:
        if _token and time.monotonic() < _expires:
            return _token
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            response = await client.post(
                os.environ["KEYCLOAK_TOKEN_URL"],
                data={"grant_type": "client_credentials", "client_id": "finops-bot",
                      "client_secret": os.environ["KEYCLOAK_CLIENT_SECRET"]},
            )
            response.raise_for_status()
            result = response.json()
        _token = result["access_token"]
        _expires = time.monotonic() + max(0, int(result["expires_in"]) - 30)
        return _token

async def authorization() -> str:
    if os.getenv("FINOPS_BOT_KUBERNETES_AUTH") == "enabled":
        token = Path("/run/finops-bot-identity/token").read_text().strip()
        if not token:
            raise RuntimeError("Bot identity token unavailable")
        return f"Kubernetes {token}"
    return f"Bearer {await access_token()}"
