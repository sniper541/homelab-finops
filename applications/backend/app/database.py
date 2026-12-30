import json
import os
from pathlib import Path

from contextlib import contextmanager
from hashlib import sha256
from threading import Lock

import psycopg
from prometheus_client import Histogram
from psycopg_pool import ConnectionPool, PoolClosed, PoolTimeout, TooManyRequests


DB_QUERY_DURATION = Histogram(
    "finops_db_query_duration_seconds",
    "Time spent executing database commands through the FinOps API",
    buckets=(.001, .003, .01, .025, .05, .1, .25, .5, 1, 2.5, 5),
)


class TimedCursor(psycopg.Cursor):
    def execute(self, query, params=None, *, prepare=None, binary=None):
        with DB_QUERY_DURATION.time():
            return super().execute(query, params, prepare=prepare, binary=binary)

    def executemany(self, query, params_seq, *, returning=False):
        with DB_QUERY_DURATION.time():
            return super().executemany(query, params_seq, returning=returning)


class DatabaseUnavailable(RuntimeError):
    pass


def _options():
    credentials_file = os.getenv("POSTGRES_CREDENTIALS_FILE")
    if credentials_file:
        # Agent atomically replaces this file when the dynamic lease rotates.
        # Read on every connection; never freeze a lease in process environment.
        try:
            credentials = json.loads(Path(credentials_file).read_text())
            username, password = credentials["username"], credentials["password"]
            if not all(isinstance(value, str) and value for value in (username, password)):
                raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            # No fallback to bootstrap credentials and no secret-bearing parse error.
            raise DatabaseUnavailable("Database credentials are unavailable") from None
    else:
        # Explicit environment mode remains for local development and CI.
        username = os.getenv("POSTGRES_USER", "finops")
        password = os.environ["POSTGRES_PASSWORD"]
    return dict(
        host=os.getenv("POSTGRES_HOST", "postgres.finops.svc.cluster.local"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        dbname=os.getenv("POSTGRES_DB", "finops"),
        user=username,
        password=password,
        connect_timeout=5,
    )


def _generation(options):
    return sha256(json.dumps(options, sort_keys=True).encode()).digest()


class LeaseConnection(psycopg.Connection):
    @classmethod
    def connect(cls, conninfo="", **kwargs):
        options = _options()
        try:
            conn = super().connect(**options, prepare_threshold=None, cursor_factory=TimedCursor)
        except psycopg.Error:
            # The pool logs connection failures. Never expose a dynamic username or DSN.
            raise DatabaseUnavailable("Database connection failed") from None
        conn.generation = _generation(options)
        return conn


def _check(conn):
    if conn.generation != _generation(_options()):
        conn.close()
        raise DatabaseUnavailable("Database lease changed")
    ConnectionPool.check_connection(conn)


def _reset(conn):
    # Transactions have ended before this callback. Clear any session state as
    # well, including temporary objects, roles and non-local custom GUCs.
    conn.autocommit = True
    try:
        conn.execute("DISCARD ALL")
    finally:
        conn.autocommit = False


_pool = None
_guard = Lock()


def open_pool(*, size=4, timeout=1.5):
    global _pool
    with _guard:
        if _pool is None:
            _pool = ConnectionPool(connection_class=LeaseConnection, min_size=0, max_size=size,
                                   max_waiting=8, max_idle=60, max_lifetime=300,
                                   timeout=timeout, reconnect_timeout=15, check=_check,
                                   reset=_reset, num_workers=2, open=True, name="finops-api")
    return _pool


def close_pool():
    global _pool
    with _guard:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def _borrow(pool):
    try:
        with pool.connection() as conn:
            yield conn
    except (PoolTimeout, PoolClosed, TooManyRequests):
        raise DatabaseUnavailable("Database temporarily unavailable") from None


def get_connection():
    # Fail closed immediately on absent/malformed injection even with idle sockets.
    options = _options()
    pool = _pool
    if pool is None:
        return psycopg.connect(**options, cursor_factory=TimedCursor)
    return _borrow(pool)
