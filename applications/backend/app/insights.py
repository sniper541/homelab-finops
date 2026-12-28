"""Bounded calendar analytics, executed inside the report's read-only snapshot."""
from datetime import timedelta
from decimal import Decimal


def money(n):
    return format(n, ".2f")


def collect(db, uid, zone, period, start, end, lower, upper, span, criteria):
    today = db.execute("SELECT (now() AT TIME ZONE %s)::date",(zone,)).fetchone()[0]
    prior = None
    if start:
        if period == "range":
            prior = max(start - timedelta(days=min((end-start).days+1,start.toordinal()-1)),start.min)
        else:
            prior = db.execute("SELECT (%s::date-%s::interval)::date",(start,span)).fetchone()[0]
    days = (end-start).days+1 if start else None
    step = "day" if days and days<=31 else "month" if days and days<=732 else "year"
    if not start:
        step = "month"
    rows = db.execute("""
        WITH ledger AS (
            SELECT t.currency, t.amount, c.type, c.name, c.id AS category_id,
                   (t.occurred_at AT TIME ZONE %(zone)s)::date AS local_day,
                   t.occurred_at >= %(lower)s::timestamptz AS active
            FROM transactions t JOIN categories c ON c.user_id=t.user_id AND c.id=t.category_id
            WHERE t.user_id=%(uid)s AND t.deleted_at IS NULL
              AND (%(wallet_id)s::bigint IS NULL OR t.wallet_id=%(wallet_id)s)
              AND (%(category_id)s::bigint IS NULL OR t.category_id=%(category_id)s)
              AND (%(currency)s::text IS NULL OR t.currency=%(currency)s
                   OR (%(currency)s='legacy' AND t.currency IS NULL))
              AND (%(kind)s::text IS NULL OR c.type=%(kind)s)
              AND (%(tag)s::text IS NULL OR EXISTS (
                  SELECT 1 FROM transaction_tags tt JOIN tags g ON (g.id,g.user_id)=(tt.tag_id,tt.user_id)
                  WHERE tt.transaction_id=t.id AND tt.user_id=t.user_id AND lower(g.name)=lower(%(tag)s)))
              AND t.occurred_at >= coalesce(%(prior)s::date::timestamp AT TIME ZONE %(zone)s,
                                            %(lower)s::timestamptz)
              AND t.occurred_at < %(upper)s::timestamptz
        ), grouped AS (
            SELECT currency, active, type, name, date_trunc(%(step)s,local_day::timestamp)::date AS bucket,
                   grouping(type,name,date_trunc(%(step)s,local_day::timestamp)) AS level,
                   sum(amount) AS total, max(amount) AS largest, min(local_day) AS first_day,
                   coalesce(sum(amount) FILTER(WHERE local_day<=%(today)s),0) AS elapsed,
                   count(*) AS n, min(category_id) AS cid
            FROM ledger
            GROUP BY currency,active,GROUPING SETS (
                (type),(type,name),(type,date_trunc(%(step)s,local_day::timestamp))
            )
        ), ranks AS (
            SELECT *,row_number() OVER (PARTITION BY currency,active,type,level
                                         ORDER BY bucket DESC,total DESC,name) AS pos
            FROM grouped
        )
        SELECT currency,active,type,name,bucket,level,total,largest,first_day,elapsed,n,cid
        FROM ranks WHERE level=3 OR (active AND ((level=1 AND pos<=5) OR (level=2 AND pos<=36)))
        ORDER BY currency NULLS LAST,level,total DESC,name
    """,dict(uid=uid,zone=zone,lower=lower,upper=upper,prior=prior,step=step,today=today,**criteria)).fetchall()
    result = {}
    for currency,active,kind,name,bucket,level,total,largest,first,elapsed,n,cid in rows:
        item = result.setdefault(currency,dict(income=Decimal(0),expense=Decimal(0),count=0,
            elapsed=Decimal(0),previous_income=Decimal(0),previous_expense=Decimal(0),
            previous_count=0,largest_expense=Decimal(0),first=None,groups=[],points={}))
        if not active:
            item["previous_"+kind] = total
            item["previous_count"] += n
        elif level==3:
            item[kind] = total
            item["count"] += n
            item["first"] = min(item["first"] or first,first)
            if kind=="expense":
                item["largest_expense"] = largest
                item["elapsed"] = elapsed
        elif level==1:
            item["groups"].append(dict(id=cid,name=name,type=kind,amount=money(total)))
        elif level==2:
            point = item["points"].setdefault(bucket,dict(date=bucket,income="0.00",expense="0.00"))
            point[kind] = money(total)
    totals = []
    for currency,item in result.items():
        first = start or item["first"]
        last = min(end or today,today)
        elapsed_days = (last-first).days+1
        average = item["elapsed"]/elapsed_days if elapsed_days>0 else None
        forecast = average*days if period=="month" and start<=today<=end else None
        income,expense = item["income"],item["expense"]
        previous = None
        if prior:
            previous = dict(start=prior,end=start-timedelta(days=1),count=item["previous_count"],
                            income=money(item["previous_income"]),expense=money(item["previous_expense"]),
                            change=money(expense-item["previous_expense"]))
        points = item["points"]
        totals.append(dict(currency=currency,count=item["count"],income=money(income),expense=money(expense),
            net=money(income-expense),largest_expense=money(item["largest_expense"]),
            daily=money(average) if average is not None else None,
            forecast=money(forecast) if forecast is not None else None,
            previous=previous,groups=item["groups"],step=step,
            points=[points[d] for d in sorted(points)[-36:]]))
    return totals
