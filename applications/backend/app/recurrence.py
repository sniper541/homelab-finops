"""Calendar arithmetic for recurring payments stored as local dates."""
from calendar import monthrange
from datetime import date, timedelta


def occurrence(first: date, anchor: date, cadence: str, interval: int, index: int) -> date:
    if index == 0:
        return first
    step = interval * index
    if cadence in ("day", "week"):
        return first + timedelta(days=step * (7 if cadence == "week" else 1))
    month_index = first.year * 12 + first.month - 1 + step * (12 if cadence == "year" else 1)
    year, month = divmod(month_index, 12)
    return date(year, month + 1, min(anchor.day, monthrange(year, month + 1)[1]))


def occurrences(first: date, anchor: date, cadence: str, interval: int, start: date, end: date):
    if first >= end:
        return
    if cadence in ("day", "week"):
        step = interval * (7 if cadence == "week" else 1)
        index = max(0, ((start - first).days + step - 1) // step)
    else:
        step = interval * (12 if cadence == "year" else 1)
        months = (start.year - first.year) * 12 + start.month - first.month
        index = max(0, months // step)
    while True:
        try:
            due = occurrence(first, anchor, cadence, interval, index)
        except (OverflowError, ValueError):
            return
        if due >= end:
            return
        if due >= start:
            yield due
        index += 1
