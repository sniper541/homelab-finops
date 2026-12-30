"""Service credentials for the trusted Telegram polling service."""
from pathlib import Path


async def authorization() -> str:
    token = Path("/run/finops-bot-identity/token").read_text().strip()
    if not token:
        raise RuntimeError("Bot identity token unavailable")
    return f"Kubernetes {token}"
