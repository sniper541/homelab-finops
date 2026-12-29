"""Small atomic imports. Store only digests and receipts, never the source file."""
import csv
import io
import json
import re
from datetime import date
from decimal import Decimal
from hashlib import sha256
from unicodedata import category
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool

from app.auth import get_current_user
from app.database import get_connection
from app.kafka import publish_transaction_created
from app.ledger import Payload, scoped
from app.preferences import browser
from app.link import PrivateRoute
from app.profile_limits import imports

router=APIRouter(prefix="/imports/csv",route_class=PrivateRoute,dependencies=[Depends(browser)])
FIELDS=["date","type","category","amount","description"]


class Upload(Payload):
    wallet_id: int = Field(gt=0,le=2**63-1)
    csv: str = Field(min_length=1,max_length=131072)


class Approval(Upload):
    receipt: UUID
    confirm: StrictBool


def digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).digest()


def invalid(line):
    raise HTTPException(422,{"row":line,"reason":"invalid_csv"})


def parse(text):
    if len(text.encode())>131072:
        raise HTTPException(413,"File too large")
    reader=csv.reader(io.StringIO(text.removeprefix("\ufeff"),newline=""),delimiter=";",strict=True)
    rows=[]
    try:
        if next(reader,None)!=FIELDS:
            invalid(1)
        for cells in reader:
            if not cells:
                continue
            if len(cells)!=5 or len(rows)>=100:
                invalid(reader.line_num)
            day,kind,name,amount,note=[v.strip() for v in cells]
            if (not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",day)
                or not 1900<=date.fromisoformat(day).year<=9998 or kind not in ("income","expense")
                or not name or len(name)>100 or len(note)>500
                or any(category(ch).startswith("C") for ch in name+note)
                or any(v.startswith(("=","+","-","@")) for v in (name,note))
                or not re.fullmatch(r"[0-9]{1,12}([.,][0-9]{1,2})?",amount)):
                invalid(reader.line_num)
            number=Decimal(amount.replace(",","."))
            if not number:
                invalid(reader.line_num)
            rows.append(dict(row=reader.line_num,date=day,type=kind,category=name,amount=format(number,".2f"),
                             description=note or None))
    except (ValueError,csv.Error):
        invalid(reader.line_num)
    if not rows:
        invalid(2)
    return rows


def process(uid,payload,receipt=None):
    rows=parse(payload.csv)
    events=[]
    source=digest([payload.wallet_id,payload.csv])
    with get_connection() as db, scoped(db,uid) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(f"csv/{uid}",))
        if receipt:
            finished=cur.execute("""SELECT payload_digest,resource_id FROM request_receipts
                WHERE user_id=%s AND action='csv.done' AND request_id=%s""",(uid,receipt)).fetchone()
            if finished:
                if finished["payload_digest"]!=source:
                    raise HTTPException(409,"Source changed")
                return {"count":finished["resource_id"],"replayed":True}
        wallet=cur.execute("""SELECT name,currency FROM wallets WHERE user_id=%s AND id=%s
                             AND archived_at IS NULL FOR SHARE""",(uid,payload.wallet_id)).fetchone()
        if not wallet:
            raise HTTPException(404,"Active wallet not found")
        pref=cur.execute("SELECT timezone FROM user_settings WHERE user_id=%s FOR SHARE",(uid,)).fetchone()
        zone=pref["timezone"] if pref else "Europe/Moscow"
        categories={(r["type"],r["name"]):r["id"] for r in cur.execute("""
            SELECT id,type,name FROM categories WHERE user_id=%s AND is_active AND name=ANY(%s::text[])
            ORDER BY id FOR SHARE""",(uid,[row["category"] for row in rows])).fetchall()}
        ids={}
        totals={"income":Decimal(0),"expense":Decimal(0)}
        for row in rows:
            cid=categories.get((row["type"],row["category"]))
            if not cid:
                invalid(row["row"])
            fingerprint=digest([uid,payload.wallet_id,cid,row["date"],row["amount"],row["description"]])
            key=UUID(bytes=fingerprint[:16])
            if key in ids:
                invalid(row["row"])
            ids[key]=(row,cid,fingerprint)
            totals[row["type"]]+=Decimal(row["amount"])
        if cur.execute("""SELECT 1 FROM request_receipts WHERE user_id=%s AND action='csv.row'
                          AND request_id=ANY(%s::uuid[]) LIMIT 1""",(uid,list(ids))).fetchone():
            raise HTTPException(409,"Duplicate import")
        signature=digest([source.hex(),zone,wallet["name"],[str(k) for k in ids]])
        if not receipt:
            if cur.execute("""SELECT count(*) AS n FROM request_receipts WHERE user_id=%s AND action='csv.preview'
                AND created_at>now()-interval '10 minutes'""",(uid,)).fetchone()["n"]>=30:
                raise HTTPException(429,"Preview limit")
            token=uuid4()
            cur.execute("""INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
                           VALUES (%s,'csv.preview',%s,%s,%s)""",(uid,token,signature,payload.wallet_id))
            return {"receipt":token,"rows":rows,"timezone":zone,"wallet":wallet["name"],"currency":wallet["currency"],
                    **{k:format(v,".2f") for k,v in totals.items()}}
        valid=cur.execute("""SELECT 1 FROM request_receipts WHERE user_id=%s AND action='csv.preview'
            AND request_id=%s AND payload_digest=%s AND created_at>clock_timestamp()-interval '10 minutes'""",
            (uid,receipt,signature)).fetchone()
        if not valid:
            raise HTTPException(409,"Preview changed or expired")
        for key,(row,cid,fingerprint) in ids.items():
            entry=cur.execute("""INSERT INTO transactions(user_id,category_id,amount,description,occurred_at,
                wallet_id,currency,source) VALUES (%s,%s,%s,%s,(%s::date+time '12:00') AT TIME ZONE %s,%s,%s,'import')
                RETURNING id,user_id,category_id,amount,currency,description,occurred_at,created_at""",
                (uid,cid,Decimal(row["amount"]),row["description"],row["date"],zone,payload.wallet_id,wallet["currency"])).fetchone()
            cur.execute("""INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
                           VALUES (%s,'csv.row',%s,%s,%s)""",(uid,key,fingerprint,entry["id"]))
            events.append(dict(entry,amount=float(entry["amount"])))
        cur.execute("""INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
                       VALUES (%s,'csv.done',%s,%s,%s)""",(uid,receipt,source,len(events)))
    for event in events:
        publish_transaction_created(event)
    return {"count":len(events),"replayed":False}


@router.post("/preview")
def preview(payload:Upload,user=Depends(get_current_user)):
    imports.check(user["id"])
    return process(user["id"],payload)


@router.post("/confirm")
def confirm(payload:Approval,user=Depends(get_current_user)):
    if not payload.confirm:
        raise HTTPException(422,"Confirmation required")
    imports.check(user["id"])
    return process(user["id"],payload,payload.receipt)
