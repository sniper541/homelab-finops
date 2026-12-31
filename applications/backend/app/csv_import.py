"""Small atomic imports. Store only digests and receipts, never the source file."""
import csv
import io
import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal
from hashlib import sha256
from unicodedata import category
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool

from app.auth import get_current_user
from app.categories import lock as lock_categories
from app.database import get_connection
from app.ledger import Payload, scoped
from app.preferences import browser
from app.link import PrivateRoute
from app.profile_limits import imports

router=APIRouter(prefix="/imports/csv",route_class=PrivateRoute,dependencies=[Depends(browser)])
FIELDS=["date","type","category","amount","description"]


MONEYOK_FIELDS=["Дата","Сумма","Валюта","Счет","Статья","Группа статей","Комментарий"]
MONEYOK_MAX_BYTES=512*1024
MONEYOK_MAX_ROWS=10000


class Upload(Payload):
    wallet_id: int = Field(gt=0,le=2**63-1)
    csv: str = Field(min_length=1,max_length=MONEYOK_MAX_BYTES)


class Approval(Upload):
    receipt: UUID
    confirm: StrictBool


def digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).digest()


def invalid(line):
    raise HTTPException(422,{"row":line,"reason":"invalid_csv"})


def is_moneyok(text):
    return text.removeprefix("\ufeff").startswith(('"Дата"\t"Сумма"', "Дата\tСумма"))


def parse(text,moneyok=False):
    if len(text.encode())>(MONEYOK_MAX_BYTES if moneyok else 131072):
        raise HTTPException(413,"File too large")
    if moneyok:
        # MoneyOK appends a BOM to individual records as well as the file.
        text=text.replace("\ufeff","")
    reader=csv.reader(io.StringIO(text.removeprefix("\ufeff"),newline=""),
                      delimiter="\t" if moneyok else ";",strict=True)
    rows=[]
    try:
        if next(reader,None)!=(MONEYOK_FIELDS if moneyok else FIELDS):
            invalid(1)
        for cells in reader:
            if not cells or moneyok and not any(v.strip() for v in cells):
                continue
            if len(cells)!=(7 if moneyok else 5) or len(rows)>=(MONEYOK_MAX_ROWS if moneyok else 100):
                invalid(reader.line_num)
            values=[v.strip() for v in cells]
            currency=""
            if moneyok:
                day,amount,currency,_,name,_,note=values
                day=day.replace(".","-")
                kind="expense" if amount.startswith("-") else "income"
                amount=amount[1:] if amount.startswith(("-","+")) else amount
                currency="RUB" if currency=="₽" else currency.upper()
            else:
                day,kind,name,amount,note=values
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
            row=dict(row=reader.line_num,date=day,type=kind,category=name,amount=format(number,".2f"),
                     description=note or None)
            if currency:
                row["currency"]=currency
            rows.append(row)
    except (ValueError,csv.Error):
        invalid(reader.line_num)
    if not rows:
        invalid(2)
    return rows


def process(uid,payload,receipt=None):
    moneyok=is_moneyok(payload.csv)
    rows=parse(payload.csv,moneyok)
    row_action="csv.moneyok" if moneyok else "csv.row"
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
        if moneyok:
            lock_categories(cur,uid)
        categories={(r["type"],r["name"]):r for r in cur.execute("""
            SELECT id,type,name,is_active FROM categories WHERE user_id=%s AND name=ANY(%s::text[])
            ORDER BY id FOR SHARE""",(uid,list({row["category"] for row in rows}))).fetchall()}
        ids={}
        occurrences=Counter()
        missing=set()
        totals={"income":Decimal(0),"expense":Decimal(0)}
        for row in rows:
            identity=(row["type"],row["category"])
            match=categories.get(identity)
            if not moneyok and (not match or not match["is_active"]):
                invalid(row["row"])
            if row.get("currency",wallet["currency"])!=wallet["currency"]:
                raise HTTPException(422,{"row":row["row"],"reason":"currency_mismatch"})
            if not match:
                missing.add(identity)
            cid=match["id"] if match else None
            values=[uid,payload.wallet_id,row["date"],row["amount"],row["description"]]
            if moneyok:
                values.extend(identity)
                row_digest=digest(values)
                occurrences[row_digest]+=1
                values.append(occurrences[row_digest])
            else:
                values.insert(2,cid)
            fingerprint=digest(values)
            key=UUID(bytes=fingerprint[:16])
            if key in ids:
                invalid(row["row"])
            ids[key]=(row,cid,fingerprint)
            totals[row["type"]]+=Decimal(row["amount"])
        if cur.execute("""SELECT 1 FROM request_receipts WHERE user_id=%s AND action=%s
                          AND request_id=ANY(%s::uuid[]) LIMIT 1""",(uid,row_action,list(ids))).fetchone():
            raise HTTPException(409,"Duplicate import")
        signature=digest([source.hex(),zone,wallet["name"],wallet["currency"],[(str(k),v[1]) for k,v in ids.items()]])
        if not receipt:
            if cur.execute("""SELECT count(*) AS n FROM request_receipts WHERE user_id=%s AND action='csv.preview'
                AND created_at>now()-interval '10 minutes'""",(uid,)).fetchone()["n"]>=30:
                raise HTTPException(429,"Preview limit")
            token=uuid4()
            cur.execute("""INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
                           VALUES (%s,'csv.preview',%s,%s,%s)""",(uid,token,signature,payload.wallet_id))
            return {"receipt":token,"rows":rows[:100],"count":len(rows),"timezone":zone,"wallet":wallet["name"],
                    "currency":wallet["currency"],"from_date":min(row["date"] for row in rows),
                    "to_date":max(row["date"] for row in rows),"new_categories":len(missing),
                    **{k:format(v,".2f") for k,v in totals.items()}}
        valid=cur.execute("""SELECT 1 FROM request_receipts WHERE user_id=%s AND action='csv.preview'
            AND request_id=%s AND payload_digest=%s AND created_at>clock_timestamp()-interval '10 minutes'""",
            (uid,receipt,signature)).fetchone()
        if not valid:
            raise HTTPException(409,"Preview changed or expired")
        created={}
        for kind,name in sorted(missing):
            row=cur.execute("""INSERT INTO categories(user_id,type,name) VALUES (%s,%s,%s)
                              RETURNING id""",(uid,kind,name)).fetchone()
            created[kind,name]=row["id"]
        cur.executemany("""WITH entry AS (
            INSERT INTO transactions(user_id,category_id,amount,description,occurred_at,wallet_id,currency,source)
            VALUES (%s,%s,%s,%s,(%s::date+time '12:00') AT TIME ZONE %s,%s,%s,'import') RETURNING id
        )
        INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
        SELECT %s,%s,%s,%s,id FROM entry""",[
            (uid,cid if cid is not None else created[row["type"],row["category"]],Decimal(row["amount"]),
             row["description"],row["date"],zone,payload.wallet_id,wallet["currency"],uid,row_action,key,fingerprint)
            for key,(row,cid,fingerprint) in ids.items()
        ])
        cur.execute("""INSERT INTO request_receipts(user_id,action,request_id,payload_digest,resource_id)
                       VALUES (%s,'csv.done',%s,%s,%s)""",(uid,receipt,source,len(ids)))
    return {"count":len(ids),"replayed":False}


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
