"""Currency precision and cached official RUB reference rates."""
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP, localcontext
from http.client import HTTPException, HTTPSConnection
from threading import Lock
from time import monotonic
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from prometheus_client import Counter, Gauge
from pydantic import AfterValidator
from typing import Annotated

CURRENCY_MINOR_UNITS = dict(RUB=2, USD=2, EUR=2, THB=2, TRY=2, AED=2, CNY=2)
SOURCE_URL = "https://www.cbr.ru/currency_base/daily/"
MOSCOW = ZoneInfo("Europe/Moscow")
MAX_XML_BYTES = 65536
FX_EFFECTIVE = Gauge("finops_fx_effective_timestamp_seconds", "Effective date of the current reference rates")
FX_REFRESH = Counter("finops_fx_refresh_total", "Attempts to update the reference rates", ["result"])
for result in ("updated", "unavailable"):
    FX_REFRESH.labels(result)


def supported_currency(value: str) -> str:
    if value not in CURRENCY_MINOR_UNITS:
        raise ValueError("Unsupported currency")
    return value


Currency = Annotated[str, AfterValidator(supported_currency)]


def rounded(amount, currency):
    return amount.quantize(Decimal(1).scaleb(-CURRENCY_MINOR_UNITS[currency]), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Rates:
    effective_date: date
    rub_per_unit: dict[str, Decimal]

    def cross(self, source, target):
        from_rub, to_rub = self.rub_per_unit.get(source), self.rub_per_unit.get(target)
        if from_rub is None or to_rub is None:
            return None
        with localcontext() as context:
            context.prec = 48
            return from_rub / to_rub


def parse_rates(body):
    # The provider publishes plain XML. Entity declarations are unnecessary.
    if len(body) > MAX_XML_BYTES or b"<!DOCTYPE" in body:
        raise ValueError("Invalid rate document")
    xml = ElementTree.fromstring(body)
    if xml.tag != "ValCurs":
        raise ValueError("Invalid rate document")
    effective = datetime.strptime(xml.get("Date", ""), "%d.%m.%Y").date()
    if effective > datetime.now(MOSCOW).date():
        raise ValueError("Future rate document")
    rates = {"RUB": Decimal(1)}
    for row in xml.findall("Valute"):
        code = row.findtext("CharCode")
        if code not in CURRENCY_MINOR_UNITS or code == "RUB":
            continue
        if code in rates:
            raise ValueError("Duplicate reference currency")
        nominal = int(row.findtext("Nominal", ""))
        value = Decimal(row.findtext("Value", "").replace(",", "."))
        if nominal <= 0 or not value.is_finite() or not 0 < value <= 10**8:
            raise ValueError("Invalid reference rate")
        with localcontext() as context:
            context.prec = 48
            rates[code] = value / nominal
    if len(rates) == 1:
        raise ValueError("No reference rates")
    return Rates(effective, rates)


class RateCache:
    def __init__(self):
        self._lock = Lock()
        self._next_refresh = 0.0
        self._snapshot = (None, True)

    def get(self):
        if monotonic() >= self._next_refresh and self._lock.acquire(blocking=False):
            try:
                if monotonic() >= self._next_refresh:
                    self._refresh()
            finally:
                self._lock.release()
        rates, failed = self._snapshot
        old = rates is not None and (datetime.now(MOSCOW).date() - rates.effective_date).days > 3
        return rates, failed or old

    def _refresh(self):
        connection = HTTPSConnection("www.cbr.ru", timeout=2)
        try:
            # The undated feed can already contain tomorrow's published rates.
            today = datetime.now(MOSCOW).strftime("%d/%m/%Y")
            connection.request("GET", f"/scripts/XML_daily.asp?date_req={today}")
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ValueError("Rate service unavailable")
                rates = parse_rates(response.read(MAX_XML_BYTES + 1))
            previous, _ = self._snapshot
            if previous is not None and rates.effective_date < previous.effective_date:
                raise ValueError("Reference rates moved backwards")
            FX_EFFECTIVE.set(datetime.combine(rates.effective_date, time.min, tzinfo=MOSCOW).timestamp())
            FX_REFRESH.labels("updated").inc()
            self._snapshot = (rates, False)
            self._next_refresh = monotonic() + 1800
        except (OSError, HTTPException, ValueError, ArithmeticError, ElementTree.ParseError):
            FX_REFRESH.labels("unavailable").inc()
            previous, _ = self._snapshot
            self._snapshot = (previous, True)
            self._next_refresh = monotonic() + 300
        finally:
            connection.close()


rate_cache = RateCache()


def valuation(rows, base, rates, stale):
    missing = []
    subtotal = Decimal(0)
    with localcontext() as context:
        context.prec = 48
        for row in rows:
            currency = row["currency"]
            multiplier = Decimal(1) if currency == base else rates.cross(currency, base) if rates else None
            if multiplier is None:
                missing.append(currency)
            else:
                subtotal += Decimal(row["balance"]) * multiplier
        subtotal = rounded(subtotal, base)
    return {
        "currency": base, "subtotal": str(subtotal), "complete": not missing, "missing": missing,
        "as_of": rates.effective_date if rates else None, "stale": stale,
        "source_url": SOURCE_URL if rates else None, "balances": rows,
    }
