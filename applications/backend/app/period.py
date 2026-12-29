"""Calendar reporting for both authenticated surfaces."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response

from pydantic import BaseModel, Field

from app.tags import clean_tags
from app.database import get_connection
from app.insights import balances, collect
from app.report_download import download
from app.profile_limits import exports, reports

Period = Literal["day", "week", "month", "quarter", "half", "year", "range", "all"]


class Filters(BaseModel, extra="forbid", strict=True):
    currency: str | None = Field(default=None, pattern=r"^([A-Z]{3}|legacy)$")
    tag: str | None = Field(default=None, max_length=64)
    kind: Literal["income","expense"] | None = None
    wallet_id: int | None = Field(default=None, gt=0, le=2**63-1)
    category_id: int | None = Field(default=None, gt=0, le=2**63-1)


def period_router(identity, *, downloads=False):
    router = APIRouter(tags=["Reports"])

    @router.get("/reports/period")
    def report(response: Response, period: Period,
               details: bool = False, previous: bool = False, through: date | None = None,
               on: date | None = None, user=Depends(identity)):
        reports.check(user["id"])
        return snapshot(response, period, on, through, user, details, previous, Filters())

    def snapshot(response, period, on, through, user, details, previous, filters):
        response.headers["Cache-Control"] = "private, no-store"
        if on and not 1900 <= on.year <= 9998:
            raise HTTPException(422, "Date outside report range")
        if period == "all" and (previous or on or through):
            raise HTTPException(422, "Unexpected calendar parameters")
        if period == "range":
            if not on or not through or previous or through < on or through.year > 9998:
                raise HTTPException(422, "Choose an ordered date range")
        elif through is not None:
            raise HTTPException(422, "Unexpected end date")
        unit = "day" if period in ("range","all") else period
        span = {"quarter":"3 months","half":"6 months"}.get(unit,"1 "+unit)
        if period=="half":
            unit = "year"
        uid = user["id"]
        with get_connection() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            db.execute("SET LOCAL statement_timeout = '5s'")
            db.execute("SET LOCAL TIME ZONE 'UTC'")
            # Build both boundaries in local civil time, then convert separately.
            # DST days are not always 24 hours. Never transform the indexed column.
            zone, start, end, lower, upper = db.execute("""
                WITH pref AS (
                    SELECT coalesce((SELECT timezone FROM user_settings WHERE user_id=%s),
                                    'Europe/Moscow') AS zone
                ), dates AS (
                    SELECT zone,date_trunc(%s,d::timestamp) +
                           CASE WHEN %s AND extract(month FROM d)>6 THEN interval '6 months'
                                ELSE interval '0 days' END AS start
                    FROM pref CROSS JOIN LATERAL (
                        SELECT coalesce(%s::date,(current_timestamp AT TIME ZONE zone)::date) AS d
                    ) anchor
                ), bounds AS (
                    SELECT zone, start - %s::interval AS start,
                           coalesce(%s::date + 1, start + %s::interval) AS finish FROM dates
                )
                SELECT zone,start::date,finish::date-1,
                       start AT TIME ZONE zone,finish AT TIME ZONE zone FROM bounds
            """, (uid, unit, period=="half", on, span if previous else "0 days", through,
                  "0 days" if previous else span)).fetchone()
            if period == "all":
                start = end = None
                lower, upper = "-infinity", "infinity"
            if details:
                criteria = filters.model_dump()
                if filters.tag is not None:
                    criteria["tag"] = clean_tags([filters.tag])[0]
                db.execute("SELECT set_config('finops.user_id',%s,true)", (str(uid),))
                totals, step = collect(db,uid,zone,period,start,end,lower,upper,span,criteria)
                data = dict(period=period,timezone=zone,start=start,end=end,totals=totals)
                if downloads:
                    data["balances"] = balances(db,uid,zone,lower,upper,step,criteria)
                return data
            rows = db.execute("""
                SELECT t.currency, count(*),
                       coalesce(sum(t.amount) FILTER (WHERE c.type='income'),0),
                       coalesce(sum(t.amount) FILTER (WHERE c.type='expense'),0)
                FROM transactions t JOIN categories c ON c.user_id=t.user_id AND c.id=t.category_id
                WHERE t.user_id=%s AND t.deleted_at IS NULL
                  AND t.occurred_at >= %s::timestamptz AND t.occurred_at < %s::timestamptz
                GROUP BY t.currency ORDER BY t.currency NULLS LAST
            """, (uid, lower, upper)).fetchall()
        return {"period":period, "timezone":zone, "start":start, "end":end,
                "totals":[{"currency":currency, "count":count,
                           "income":format(income, ".2f"), "expense":format(expense, ".2f"),
                           "net":format(income-expense, ".2f")}
                          for currency,count,income,expense in rows]}

    if downloads:
        @router.post("/reports/filtered/{fmt}")
        def filtered(fmt: Literal["json","csv","xlsx"], filters: Filters, period: Period, response: Response,
                     on: date | None = None, through: date | None = None, user=Depends(identity)):
            limit = reports if fmt == "json" else exports
            limit.check(user["id"])
            data = snapshot(response, period, on, through, user, True, False, filters)
            data["filtered"] = True
            return data if fmt == "json" else download(data, fmt)

        @router.get("/reports/export/{fmt}", response_class=Response)
        def export(fmt: Literal["csv", "xlsx"], period: Period, response: Response,
                   on: date | None = None, through: date | None = None, user=Depends(identity)):
            exports.check(user["id"])
            data = snapshot(response, period, on, through, user, True, False, Filters())
            return download(data, fmt)

    return router
