"""Test a pooled database connection only when it has been sitting idle.

SQLAlchemy's pool_pre_ping runs BEGIN + SELECT 1 + ROLLBACK before EVERY use of a connection.
The database is outside Railway's network, so each of those is billed egress on Supabase, and
they were about half of all statements. A connection used seconds ago does not need the test, so
this one runs only after IDLE_SECONDS without use, as a single round trip. A dead connection is
replaced before the caller sees it, as with pool_pre_ping.

Kill switch: DB_PING_IDLE_SECONDS=0 brings back pool_pre_ping (a test before every use).
"""
import os
import time

from sqlalchemy import event, exc

DEFAULT_IDLE_SECONDS = 30.0


def idle_seconds(environ=None) -> float:
    env = os.environ if environ is None else environ
    try:
        return max(0.0, float(env.get("DB_PING_IDLE_SECONDS", "") or DEFAULT_IDLE_SECONDS))
    except (TypeError, ValueError):
        return DEFAULT_IDLE_SECONDS


def install(engine, idle=None) -> bool:
    """Attach the idle-only test to a Postgres engine. False when nothing was attached."""
    idle = idle_seconds() if idle is None else idle
    if idle <= 0 or engine.dialect.name != "postgresql":
        return False
    _attach(engine, idle)
    return True


def _attach(engine, idle):
    @event.listens_for(engine, "checkin")
    def _used(_dbapi_conn, record):
        record.info["last_used"] = time.monotonic()

    @event.listens_for(engine, "checkout")
    def _test_if_idle(dbapi_conn, record, _proxy):
        last = record.info.get("last_used")          # a brand-new connection has none
        if last is None or time.monotonic() - last < idle:
            return
        try:
            _ping(dbapi_conn)
        except Exception as e:
            raise exc.DisconnectionError("idle connection is dead") from e    # the pool reconnects


def _ping(dbapi_conn):
    had = getattr(dbapi_conn, "autocommit", None)
    if had is False:
        dbapi_conn.autocommit = True                 # no BEGIN / ROLLBACK around it
    try:
        cur = dbapi_conn.cursor()
        try:
            cur.execute("SELECT 1")
            cur.fetchone()
        finally:
            cur.close()
    finally:
        if had is False and not getattr(dbapi_conn, "closed", 0):
            dbapi_conn.autocommit = False
