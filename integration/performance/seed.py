"""Seed only the disposable loopback benchmark database."""
import os

import psycopg

from app.passwords import hash_password


if os.environ.get("POSTGRES_HOST") != "127.0.0.1" or os.environ.get("POSTGRES_DB") != "finops_test":
    raise SystemExit("The benchmark requires the disposable loopback database")
password_hash = hash_password("synthetic load test password")
with psycopg.connect(
    host="127.0.0.1",
    dbname="finops_test",
    user="finops_test",
    password=os.environ["POSTGRES_PASSWORD"],
) as db:
    if db.execute("SELECT EXISTS (SELECT 1 FROM users)").fetchone()[0]:
        raise SystemExit("The benchmark requires an empty database")
    for profile in range(1, 54):
        user_id = db.execute(
            "INSERT INTO users (telegram_id) VALUES (%s) RETURNING id", (8000000000 + profile,)
        ).fetchone()[0]
        db.execute(
            """INSERT INTO native_auth_credentials (user_id, email_normalized, email_verified_at, password_hash)
               VALUES (%s, %s, now(), %s)""",
            (user_id, f"load-{profile}@finops.test", password_hash),
        )
        db.execute(
            "INSERT INTO native_auth_totp (user_id, encrypted_secret, pending_until, last_counter) VALUES (%s, %s, now(), 0)",
            (user_id, b"synthetic password-only test"),
        )
        db.execute(
            "INSERT INTO wallets (user_id, name, kind, currency) VALUES (%s, %s, 'cash', 'RUB')",
            (user_id, f"Load wallet {profile}"),
        )
        db.execute(
            "INSERT INTO categories (user_id, type, name) VALUES (%s, 'expense', 'Load expense')",
            (user_id,),
        )
