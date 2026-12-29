"""Verify the polling service's pod-bound Kubernetes identity."""
import json
from functools import lru_cache
from http.client import HTTPSConnection, HTTPException as HTTPClientError
from pathlib import Path
from ssl import create_default_context
from threading import BoundedSemaphore

from fastapi import HTTPException

_REVIEW_FILES = Path("/run/finops/token-review")
_AUDIENCE = "finops-bot-api"
_USERNAME = "system:serviceaccount:finops:finops-bot"
_SLOTS = BoundedSemaphore(4)


@lru_cache(maxsize=1)
def _cluster_tls():
    return create_default_context(cafile=str(_REVIEW_FILES / "ca.crt"))


def _review(token: str) -> dict:
    reviewer = (_REVIEW_FILES / "token").read_text().strip()
    body = json.dumps({
        "apiVersion": "authentication.k8s.io/v1",
        "kind": "TokenReview",
        "spec": {"token": token, "audiences": [_AUDIENCE]},
    })
    connection = HTTPSConnection("kubernetes.default.svc", timeout=2, context=_cluster_tls())
    try:
        connection.request("POST", "/apis/authentication.k8s.io/v1/tokenreviews",
                           body=body, headers={"Content-Type": "application/json",
                                               "Authorization": f"Bearer {reviewer}"})
        response = connection.getresponse()
        if response.status != 201:
            raise OSError("TokenReview unavailable")
        return json.loads(response.read(32768))["status"]
    finally:
        connection.close()


def require_polling_identity(token: str) -> None:
    if not token.isascii() or not token.isprintable() or not 1 <= len(token) <= 8192:
        raise HTTPException(401, "Invalid bot credential")
    if not _SLOTS.acquire(blocking=False):
        raise HTTPException(503, "Bot authentication unavailable")
    try:
        status = _review(token)
        user = status.get("user", {})
        pod_uids = user.get("extra", {}).get("authentication.kubernetes.io/pod-uid", [])
        valid = (
            status.get("authenticated") is True
            and status.get("audiences") == [_AUDIENCE]
            and user.get("username") == _USERNAME
            and isinstance(pod_uids, list) and len(pod_uids) == 1 and bool(pod_uids[0])
        )
    except (OSError, HTTPClientError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(503, "Bot authentication unavailable") from None
    finally:
        _SLOTS.release()
    if not valid:
        raise HTTPException(401, "Invalid bot credential")
