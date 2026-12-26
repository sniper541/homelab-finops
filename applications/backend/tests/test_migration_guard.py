"""Disposable PostgreSQL only. No live credentials, no persistent schema changes."""
import os
from pathlib import Path
import runpy

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


@pytest.mark.parametrize("legacy", ["absent", "empty", "populated"])
def test_historical_upgrade_guard(legacy, monkeypatch):
    assert os.environ.get("POSTGRES_DB") == "finops_test"
    assert os.environ["POSTGRES_HOST"] in {"127.0.0.1", "localhost"}
    assert not os.getenv("POSTGRES_CREDENTIALS_FILE")
    url = sa.URL.create("postgresql+psycopg", username=os.environ["POSTGRES_USER"],
                        password=os.environ["POSTGRES_PASSWORD"], host=os.environ["POSTGRES_HOST"],
                        port=int(os.environ["POSTGRES_PORT"]), database="finops_test")
    engine = sa.create_engine(url)
    rev = next((Path(__file__).resolve().parents[1] / "migrations/versions").glob("4d68481b1a7f_*.py"))
    upgrade = runpy.run_path(str(rev))["upgrade"]
    with engine.connect() as conn:
        with conn.begin_nested() as sandbox:
            conn.exec_driver_sql("CREATE SCHEMA isolated_migration_case")
            conn.exec_driver_sql("SET LOCAL search_path TO isolated_migration_case")
            if legacy != "absent":
                conn.exec_driver_sql("CREATE TABLE transactions (id bigint PRIMARY KEY)")
            if legacy == "populated":
                conn.exec_driver_sql("INSERT INTO transactions VALUES (42)")
            monkeypatch.setitem(upgrade.__globals__, "op", Operations(MigrationContext.configure(conn)))
            if legacy == "populated":
                with pytest.raises(RuntimeError, match="reviewed data migration"):
                    upgrade()
                assert conn.exec_driver_sql("SELECT id FROM transactions").scalar_one() == 42
            else:
                upgrade()
                assert "user_id" in {c["name"] for c in sa.inspect(conn).get_columns("transactions", schema="isolated_migration_case")}
            sandbox.rollback()
    engine.dispose()
