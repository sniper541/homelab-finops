import pytest
from fastapi import HTTPException

from app import bot_identity


@pytest.mark.parametrize(
    "authenticated,audiences,username,pod_uid,expected",
    [
        (True, ["finops-bot-api"], "system:serviceaccount:finops:finops-bot", ["pod-uid"], None),
        (False, ["finops-bot-api"], "system:serviceaccount:finops:finops-bot", ["pod-uid"], 401),
        (True, [], "system:serviceaccount:finops:finops-bot", ["pod-uid"], 401),
        (True, ["finops-bot-api"], "system:serviceaccount:default:finops-bot", ["pod-uid"], 401),
        (True, ["finops-bot-api"], "system:serviceaccount:finops:finops-bot", [], 401),
    ],
)
def test_polling_identity_is_pod_bound(authenticated, audiences, username, pod_uid, expected, monkeypatch):
    monkeypatch.setattr(bot_identity, "_review", lambda token: {
        "authenticated": authenticated,
        "audiences": audiences,
        "user": {
            "username": username,
            "extra": {"authentication.kubernetes.io/pod-uid": pod_uid},
        },
    })
    if expected is None:
        bot_identity.require_polling_identity("test-token")
    else:
        with pytest.raises(HTTPException) as rejection:
            bot_identity.require_polling_identity("test-token")
        assert rejection.value.status_code == expected
