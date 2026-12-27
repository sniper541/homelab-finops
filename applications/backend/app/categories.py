"""One category library per ledger, with optional subcategories."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, Field
from psycopg.errors import UniqueViolation

from app.auth import get_current_user
from app.database import get_connection
from app.ledger import Color, Name, Payload, scoped

router = APIRouter(prefix="/categories")
DEFAULTS = {
    "expense": ("Продукты", "Рестораны и кафе", "Транспорт", "Такси", "Автомобиль", "Жильё", "ЖКХ",
                "Интернет и связь", "Здоровье", "Аптеки", "Спорт", "Одежда", "Красота", "Путешествия",
                "Развлечения", "Подписки", "Образование", "Домашние животные", "Маркетплейсы", "Подарки",
                "Кредиты", "Налоги", "Другие расходы"),
    "income": ("Зарплата", "Премия", "Подработка", "Фриланс", "Проценты по вкладам", "Кешбэк",
               "Инвестиции", "Аренда", "Подарки", "Возвраты", "Другие доходы"),
}
FIELDS = """id,user_id,type,name,icon,color,parent_id,sort_order,is_active,
            created_at,updated_at,updated_at AS version"""


class CategoryUpdateRequest(Payload):
    name: Name | None = None
    icon: str | None = Field(default=None, max_length=32)
    color: Color | None = None
    parent_id: int | None = Field(default=None, gt=0, le=2**63-1)
    sort_order: int = Field(default=0, ge=-100000, le=100000)
    version: AwareDatetime | None = None


class CategoryCreateRequest(CategoryUpdateRequest):
    name: Name
    type: str


def lock(cur, uid):
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(f"categories/{uid}",))


def existing(cur, uid, cid):
    if not 0 < cid < 2**63:
        raise HTTPException(404, "Category not found")
    row=cur.execute(f"SELECT {FIELDS} FROM categories WHERE user_id=%s AND id=%s FOR UPDATE",
                    (uid,cid)).fetchone()
    if not row:
        raise HTTPException(404, "Category not found")
    return row


def guard(cur, uid, kind, parent, cid=None):
    if parent is not None:
        row=existing(cur,uid,parent)
        if not row["is_active"] or row["type"]!=kind:
            raise HTTPException(404, "Active parent not found")
        if parent==cid or row["parent_id"] is not None:
            raise HTTPException(409, "Only one level of subcategories is supported")
    if cid and cur.execute("SELECT 1 FROM categories WHERE user_id=%s AND parent_id=%s LIMIT 1",
                           (uid,cid)).fetchone():
        raise HTTPException(409, "Reassign subcategories first")


def get_categories(type=None, current_user=None, archived=False):
    if type is not None and type not in DEFAULTS:
        raise HTTPException(400,"Invalid category type")
    uid=current_user["id"]
    with get_connection() as db, scoped(db,uid) as cur:
        return cur.execute(f"""SELECT {FIELDS} FROM categories WHERE user_id=%s AND is_active=%s
                               AND (%s::text IS NULL OR type=%s) ORDER BY type,sort_order,name,id""",
                           (uid,not archived,type,type)).fetchall()


@router.get("")
def listing(type: str | None=None, archived: bool=False, user=Depends(get_current_user)):
    return get_categories(type,user,archived)


@router.post("/defaults")
def defaults(user=Depends(get_current_user)):
    uid=user["id"]
    added=0
    with get_connection() as db, scoped(db,uid) as cur:
        lock(cur,uid)
        for kind,names in DEFAULTS.items():
            cur.execute("""INSERT INTO categories(user_id,type,name)
                           SELECT %s,%s,n FROM unnest(%s::text[]) n
                           ON CONFLICT (user_id,type,name) DO NOTHING""",(uid,kind,list(names)))
            added+=cur.rowcount
    return {"added":added}


@router.post("")
def create(payload:CategoryCreateRequest,user=Depends(get_current_user)):
    uid=user["id"]
    if payload.type not in DEFAULTS:
        raise HTTPException(400,"Invalid category type")
    if "\x00" in payload.name+(payload.icon or ""):
        raise HTTPException(422,"Invalid category")
    with get_connection() as db, scoped(db,uid) as cur:
        lock(cur,uid)
        guard(cur,uid,payload.type,payload.parent_id)
        try:
            return cur.execute(f"""INSERT INTO categories(user_id,type,name,icon,color,parent_id,sort_order)
                                   VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING {FIELDS}""",
                               (uid,payload.type,payload.name,payload.icon,payload.color,
                                payload.parent_id,payload.sort_order)).fetchone()
        except UniqueViolation:
            raise HTTPException(409,"Name already used") from None


@router.patch("/{category_id}")
def patch(category_id:int,payload:CategoryUpdateRequest,user=Depends(get_current_user)):
    uid=user["id"]
    with get_connection() as db, scoped(db,uid) as cur:
        lock(cur,uid)
        row=existing(cur,uid,category_id)
        if not row["is_active"]:
            raise HTTPException(404,"Category not found")
        if payload.version and payload.version!=row["version"]:
            raise HTTPException(409,"Category changed")
        row.update(payload.model_dump(exclude_unset=True))
        if not row["name"] or "\x00" in row["name"]+(row["icon"] or ""):
            raise HTTPException(422,"Invalid category")
        if row["parent_id"]:
            guard(cur,uid,row["type"],row["parent_id"],category_id)
        try:
            return cur.execute(f"""UPDATE categories SET name=%s,icon=%s,color=%s,parent_id=%s,
                                   sort_order=%s,updated_at=clock_timestamp()
                                   WHERE user_id=%s AND id=%s RETURNING {FIELDS}""",
                               (row["name"],row["icon"],row["color"],row["parent_id"],
                                row["sort_order"],uid,category_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409,"Name already used") from None


def visibility(uid,cid,restore,version):
    with get_connection() as db, scoped(db,uid) as cur:
        lock(cur,uid)
        row=existing(cur,uid,cid)
        if version and row["version"]!=version:
            raise HTTPException(409,"Category changed")
        if row["is_active"]==restore:
            raise HTTPException(404,"Category not found")
        if restore and row["parent_id"]:
            guard(cur,uid,row["type"],row["parent_id"])
        if not restore and cur.execute("SELECT 1 FROM categories WHERE user_id=%s AND parent_id=%s AND is_active",
                                       (uid,cid)).fetchone():
            raise HTTPException(409,"Archive active children first")
        cur.execute("UPDATE categories SET is_active=%s,updated_at=clock_timestamp() WHERE user_id=%s AND id=%s",
                    (restore,uid,cid))
    return {"status":"restored" if restore else "deleted"}


@router.delete("/{category_id}")
def archive(category_id:int,version:AwareDatetime|None=None,user=Depends(get_current_user)):
    return visibility(user["id"],category_id,False,version)


@router.post("/{category_id}/restore")
def restore(category_id:int,version:AwareDatetime|None=None,user=Depends(get_current_user)):
    return visibility(user["id"],category_id,True,version)
