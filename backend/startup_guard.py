"""Run the app's startup database steps without ever freezing a deploy.

What went wrong (2026-12-09): two deploys started together. Instance A read the
`bots` table and left that transaction open; instance B's ALTER TABLE queued
behind it; A's next UPDATE queued behind B. Postgres cannot see that deadlock
(A's first connection is idle, not waiting), so both hung until Railway's
5-minute health check killed them.

Two rules stop it:
  1. Every step ends its transaction, so no step holds locks while a later one waits.
  2. A statement waits at most STARTUP_LOCK_TIMEOUT_MS for a lock, then is skipped
     with a warning. The steps are idempotent and the pre-deploy migration has
     already run them, so the app still starts.

Switch: STARTUP_LOCK_TIMEOUT_MS=0 removes the limit (rule 1 always applies).
"""
import logging
import os
from contextlib import contextmanager

from sqlalchemy import event

log = logging.getLogger("migrations")

DEFAULT_LOCK_TIMEOUT_MS = 3000


def lock_timeout_ms() -> int:
    try:
        return max(0, int(os.environ.get("STARTUP_LOCK_TIMEOUT_MS", DEFAULT_LOCK_TIMEOUT_MS)))
    except ValueError:
        return DEFAULT_LOCK_TIMEOUT_MS


@contextmanager
def limited_lock_wait(engine):
    """Cap lock waits on every connection `engine` opens inside the block (Postgres only)."""
    ms = lock_timeout_ms()
    if engine.dialect.name != "postgresql" or not ms:
        yield
        return

    def _on_connect(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute(f"SET lock_timeout = {ms}")
        cur.close()
        dbapi_conn.commit()  # a SET inside a transaction is undone by its rollback

    def _on_error(ctx):
        if getattr(ctx.original_exception, "pgcode", None) == "55P03":  # lock_not_available
            log.warning("startup step skipped, table busy for over %d ms: %s",
                        ms, " ".join((ctx.statement or "").split())[:160])

    engine.dispose()  # connections opened earlier would not have the limit
    event.listen(engine, "connect", _on_connect)
    event.listen(engine, "handle_error", _on_error)
    try:
        yield
    finally:
        event.remove(engine, "connect", _on_connect)
        event.remove(engine, "handle_error", _on_error)
        engine.dispose()  # normal requests must not inherit the limit


def run_steps(db, steps):
    """Run each startup step in order, ending its transaction before the next."""
    for step in steps:
        try:
            step()
        finally:
            db.session.rollback()
