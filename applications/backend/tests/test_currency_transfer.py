from uuid import uuid4

import anyio
import pytest


@pytest.mark.anyio
async def test_manual_transfer_is_directional_atomic_and_idempotent(client, users, issue_token):
    auth = {"Authorization": f"Bearer {issue_token(users[0]['sub'])}"}

    async def wallet(currency, opening_balance):
        response = await client.post("/wallets", headers={**auth, "Idempotency-Key": str(uuid4())},
                                     json=dict(name=currency, kind="cash", currency=currency,
                                               opening_balance=opening_balance))
        assert response.status_code == 200
        return response.json()["id"]

    rub = await wallet("RUB", "10")
    thb = await wallet("THB", "1")
    body = {"from_wallet": thb, "to_wallet": rub, "amount": "0.05"}
    headers = {**auth, "Idempotency-Key": str(uuid4())}
    for invalid in ({}, {"exchange_rate": "0.01"}, {"exchange_rate": "1.0000000000001"}):
        response = await client.post("/transfers", headers=headers, json={**body, **invalid})
        assert response.status_code == 422

    rate = "2.1"
    responses = []

    async def transfer():
        responses.append(await client.post("/transfers", headers=headers,
                                           json={**body, "exchange_rate": rate}))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(transfer)
        tasks.start_soon(transfer)

    assert [response.status_code for response in responses] == [200, 200]
    assert responses[0].json() == responses[1].json()
    response = await client.post("/transfers", headers=headers, json={**body, "exchange_rate": "2"})
    assert response.status_code == 409

    wallets = await client.get("/wallets", headers=auth)
    assert {row["currency"]: row["balance"] for row in wallets.json()} == {
        "RUB": "10.1100", "THB": "0.9500",
    }
    totals = await client.get("/wallets/totals", headers=auth)
    assert {row["currency"]: row["balance"] for row in totals.json()} == {
        "RUB": "10.1100", "THB": "0.9500",
    }
    export = (await client.get("/me/ledger.json", headers=auth)).json()
    assert export["transactions"] == []
    transfer_row, = export["transfers"]
    assert transfer_row["currency"] == "THB"
    assert transfer_row["amount"] == "0.0500"
    assert transfer_row["to_currency"] == "RUB"
    assert transfer_row["to_amount"] == "0.1100"
    assert transfer_row["exchange_rate"] == "2.100000000000"
    assert transfer_row["rate_source"] == "manual"
    assert transfer_row["rate_manual"] is True
    assert transfer_row["rate_observed_at"]
