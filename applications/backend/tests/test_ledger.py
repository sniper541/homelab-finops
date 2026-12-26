"""Storage invariants exercised only with disposable finops_test fixtures."""
import uuid
import psycopg
import pytest
from app.database import get_connection


def test_wallet_boundaries(users):
    a, b = [u["id"] for u in users]
    with get_connection() as db:
        def wallet(owner, name, currency):
            return db.execute("INSERT INTO wallets(user_id,name,kind,currency) VALUES (%s,%s,'cash',%s) RETURNING id",
                              (owner, name, currency)).fetchone()[0]

        src = wallet(a, "one", "RUB")
        dst = wallet(a, "two", "RUB")
        foreign = wallet(b, "one", "RUB")
        usd = wallet(a, "other", "USD")
        key = uuid.uuid4()

        def move(target, amount="12.01"):
            db.execute("INSERT INTO transfers(user_id,from_wallet,to_wallet,currency,amount,request_id) VALUES (%s,%s,%s,'RUB',%s,%s)",
                       (a, src, target, amount, key))

        for target, amount in [(src,"1"), (foreign,"1"), (usd,"1"), (dst,"0"), (dst,"NaN")]:
            with pytest.raises(psycopg.IntegrityError), db.transaction():
                move(target, amount)
        move(dst)
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            move(dst)
        assert db.execute("SELECT count(*) FROM transactions").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM transfers").fetchone()[0] == 1
        db.rollback()


def test_category_parent_requires_same_owner_and_type(users):
    a, b = [u["id"] for u in users]
    with get_connection() as db:
        parent = db.execute("INSERT INTO categories(user_id,type,name) VALUES (%s,'income','parent') RETURNING id", (a,)).fetchone()[0]
        for owner, kind in [(b,'income'), (a,'expense')]:
            with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
                db.execute("INSERT INTO categories(user_id,type,name,parent_id) VALUES (%s,%s,'child',%s)", (owner,kind,parent))
        db.rollback()
