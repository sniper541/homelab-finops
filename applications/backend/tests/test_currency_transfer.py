from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock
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


@pytest.mark.anyio
async def test_reference_rates_and_native_entries(client, users, issue_token, monkeypatch):
    from app.currencies import parse_rates, rate_cache

    rates = parse_rates(b"""<ValCurs Date="24.12.2025">
        <Valute><CharCode>USD</CharCode><Nominal>1</Nominal><Value>80,0</Value></Valute>
        <Valute><CharCode>THB</CharCode><Nominal>10</Nominal><Value>25,0</Value></Valute>
    </ValCurs>""")
    assert rates.cross("THB", "USD") == Decimal("0.03125")
    assert rates.cross("USD", "THB") == Decimal("32")

    auth = {"Authorization": f"Bearer {issue_token(users[0]['sub'])}"}

    def key():
        return {**auth, "Idempotency-Key": str(uuid4())}

    async def wallet(currency, amount):
        result = await client.post("/wallets", headers=key(),
                                   json=dict(name=currency, kind="cash", currency=currency,
                                             opening_balance=amount))
        assert result.status_code == 200
        return result.json()["id"]

    usd = await wallet("USD", "10")
    thb = await wallet("THB", "100")
    rub = await wallet("RUB", "10")
    monkeypatch.setattr(rate_cache, "get", lambda: (rates, False))
    valuation = (await client.get("/wallets/valuation", headers=auth)).json()
    assert valuation["complete"] and valuation["subtotal"] == "1060.00"
    assert date.fromisoformat(valuation["as_of"]) == rates.effective_date

    pref = (await client.get("/me/preferences", headers=auth)).json()
    result = await client.put("/me/preferences", headers=auth, json=dict(pref, base_currency="USD"))
    assert result.status_code == 200
    valuation = (await client.get("/wallets/valuation", headers=auth)).json()
    assert valuation["subtotal"] == "13.25" and valuation["currency"] == "USD"
    assert len(valuation["balances"]) == 3

    transfer = dict(from_wallet=usd, to_wallet=thb, amount="1", use_reference_rate=True)
    headers = key()
    response = await client.post("/transfers", headers=headers, json=transfer)
    assert response.status_code == 200
    monkeypatch.setattr(rate_cache, "get", lambda: (rates, True))
    assert (await client.get("/wallets/valuation", headers=auth)).json()["stale"]
    assert (await client.post("/transfers", headers=key(), json=transfer)).status_code == 422
    monkeypatch.setattr(rate_cache, "get", lambda: (None, True))
    replay = await client.post("/transfers", headers=headers, json=transfer)
    assert replay.status_code == 200 and replay.json() == response.json()
    valuation = (await client.get("/wallets/valuation", headers=auth)).json()
    assert not valuation["complete"] and set(valuation["missing"]) == {"RUB", "THB"}
    assert valuation["subtotal"] == "9.00"

    entry = dict(wallet_id=usd, type="expense", new_category="Food", amount="3.50",
                 occurred_at="2025-03-01T12:00:00+03:00")
    result = await client.post("/entries", headers=key(), json=entry)
    assert result.status_code == 200
    row, = (await client.get("/transactions", headers=auth)).json()
    assert row["currency"] == "USD"
    edit = dict(entry, wallet_id=rub, version=row["version"], new_category=None,
                category_id=row["category"]["id"])
    assert (await client.put(f"/entries/{row['id']}", headers=key(), json=edit)).status_code == 422

    rub_entry = dict(entry, wallet_id=rub, new_category=None, category_id=row["category"]["id"], amount="2.00")
    assert (await client.post("/entries", headers=key(), json=rub_entry)).status_code == 200
    summary = (await client.get("/reports/summary", headers=auth)).json()
    assert summary["balance"] is None
    assert {item["currency"]: item["expense"] for item in summary["currencies"]} == {"RUB": 2, "USD": 3.5}

    exported = (await client.get("/me/ledger.json", headers=auth)).json()
    stored, = exported["transfers"]
    assert stored["rate_source"] == "cbr" and not stored["rate_manual"]
    assert stored["to_amount"] == "32.0000" and stored["exchange_rate"] == "32.000000000000"

def test_reference_rates_request_uses_moscow_date(monkeypatch):
    from app import currencies

    clock = MagicMock(wraps=datetime)
    clock.now.return_value = datetime(2026, 12, 30, 20, tzinfo=currencies.MOSCOW)
    monkeypatch.setattr(currencies, "datetime", clock)
    transport = MagicMock()
    monkeypatch.setattr(currencies, "HTTPSConnection", transport)
    response = transport.return_value.getresponse.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = b"""<ValCurs Date="30.12.2026">
        <Valute><CharCode>USD</CharCode><Nominal>1</Nominal><Value>80,0</Value></Valute>
    </ValCurs>"""

    rates, stale = currencies.RateCache().get()

    clock.now.assert_called_with(currencies.MOSCOW)
    transport.return_value.request.assert_called_once_with(
        "GET", "/scripts/XML_daily.asp?date_req=30/12/2026"
    )
    assert rates.effective_date == date(2026, 12, 30)
    assert not stale
    with pytest.raises(ValueError, match="Future rate document"):
        currencies.parse_rates(response.read.return_value.replace(b"30.12.2026", b"31.12.2026"))
