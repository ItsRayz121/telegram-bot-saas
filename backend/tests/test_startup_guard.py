"""Startup database steps: each one ends its transaction, lock waits are capped.

The two-instance freeze itself needs a real Postgres; see REVERT.md for how it was reproduced.
Run from the repo root:  python -m pytest backend/tests/test_startup_guard.py
"""
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import create_engine, text

from backend import startup_guard as sg


def test_every_step_releases_its_transaction_before_the_next():
    calls = []
    db = NS(session=NS(rollback=lambda: calls.append("release")))
    sg.run_steps(db, [lambda: calls.append("a"), lambda: calls.append("b")])
    assert calls == ["a", "release", "b", "release"]


def test_a_failing_step_still_releases_and_is_not_hidden():
    calls = []
    db = NS(session=NS(rollback=lambda: calls.append("release")))
    with pytest.raises(ZeroDivisionError):
        sg.run_steps(db, [lambda: 1 / 0])
    assert calls == ["release"]


def test_timeout_setting(monkeypatch):
    monkeypatch.delenv("STARTUP_LOCK_TIMEOUT_MS", raising=False)
    assert sg.lock_timeout_ms() == 3000
    for raw, want in (("0", 0), ("10000", 10000), ("junk", 3000), ("-5", 0)):
        monkeypatch.setenv("STARTUP_LOCK_TIMEOUT_MS", raw)
        assert sg.lock_timeout_ms() == want


def test_sqlite_is_left_alone():
    eng = create_engine("sqlite://")
    with eng.connect() as c:
        c.execute(text("CREATE TABLE t (x INTEGER)"))
        c.commit()
    with sg.limited_lock_wait(eng), eng.connect() as c:  # a dispose() would drop the table
        assert c.execute(text("SELECT count(*) FROM t")).scalar() == 0
