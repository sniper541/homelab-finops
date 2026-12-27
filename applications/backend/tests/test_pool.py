import json
import os

import pytest

from app import database


@pytest.fixture
def pool(migrated_db):
    pool = database.open_pool(size=1, timeout=1)
    try:
        yield pool
    finally:
        database.close_pool()


def test_reuse_reset_rollback_and_bound(pool):
    with database.get_connection() as db:
        pid = db.info.backend_pid
        db.execute("SET finops.user_id = '777'")
        db.execute("CREATE TEMP TABLE tenant_only (id integer)")
        with pytest.raises(database.DatabaseUnavailable):
            with database.get_connection():
                pytest.fail("pool limit exceeded")
    with pytest.raises(ValueError):
        with database.get_connection() as db:
            assert db.info.backend_pid == pid
            assert not db.execute("SELECT current_setting('finops.user_id', true)").fetchone()[0]
            assert db.execute("SELECT to_regclass('pg_temp.tenant_only')").fetchone()[0] is None
            db.execute("CREATE TABLE must_roll_back (id integer)")
            raise ValueError()
    with database.get_connection() as db:
        assert db.info.backend_pid == pid
        assert db.execute("SELECT to_regclass('must_roll_back')").fetchone()[0] is None
    assert pool.get_stats()["pool_size"] == 1


def test_vault_change_and_invalid_file(pool, tmp_path, monkeypatch):
    creds = tmp_path / "lease"
    old = {"username":os.environ["POSTGRES_USER"],"password":os.environ["POSTGRES_PASSWORD"]}
    creds.write_text(json.dumps(old))
    monkeypatch.setenv("POSTGRES_CREDENTIALS_FILE", str(creds))
    with database.get_connection() as db:
        pid = db.info.backend_pid
        db.execute("CREATE ROLE replacement_lease LOGIN PASSWORD 'synthetic-only'")
    try:
        creds.write_text("invalid")
        with pytest.raises(database.DatabaseUnavailable):
            database.get_connection()
        tmp = tmp_path / "new"
        tmp.write_text(json.dumps({"username":"replacement_lease","password":"synthetic-only"}))
        tmp.replace(creds)
        with database.get_connection() as db:
            assert db.info.backend_pid != pid
            assert db.execute("SELECT current_user").fetchone()[0] == "replacement_lease"
    finally:
        database.close_pool()
        creds.write_text(json.dumps(old))
        with database.get_connection() as db:
            db.execute("DROP ROLE replacement_lease")


@pytest.mark.anyio
async def test_real_lifespan_and_pool_exhaustion(client, users, issue_token):
    from app.main import app
    from prometheus_client import REGISTRY
    from contextlib import ExitStack

    async with app.router.lifespan_context(app):
        assert (await client.get("/health/ready")).status_code == 200
        assert REGISTRY.get_sample_value("finops_db_pool", {"stat":"pool_max"}) == 4
        headers = {"Authorization":"Bearer "+issue_token(users[0]["sub"])}
        with ExitStack() as stack:
            for _ in range(4):
                stack.enter_context(database.get_connection())
            res = await client.get("/wallets", headers=headers)
            assert res.status_code == 503 and res.headers["Retry-After"] == "2"
        assert (await client.get("/wallets", headers=headers)).status_code == 200
    assert database._pool is None


def test_concurrent_reuse(migrated_db):
    from concurrent.futures import ThreadPoolExecutor

    def request(i):
        with database.get_connection() as db:
            assert not db.execute("SELECT current_setting('finops.user_id', true)").fetchone()[0]
            db.execute("SELECT set_config('finops.user_id',%s,true)", (str(i),))
            assert db.execute("SELECT current_setting('finops.user_id')").fetchone()[0] == str(i)
            return db.info.backend_pid

    database.open_pool()
    try:
        with ThreadPoolExecutor(max_workers=8) as workers:
            pids = list(workers.map(request, range(1, 81)))
        assert len(set(pids)) <= 4
    finally:
        database.close_pool()
