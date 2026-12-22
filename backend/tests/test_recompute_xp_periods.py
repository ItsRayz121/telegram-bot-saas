"""recompute_xp_periods must give the same rolling-window values as before,
while only writing rows whose value actually changes.

Run from the repo root:  python -m pytest backend/tests/test_recompute_xp_periods.py
"""
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from sqlalchemy import event

from backend.models import db, OfficialMember, XpEvent
import backend.assistant.hub_models  # noqa: F401  (registers hub tables referenced by FKs)
from backend.scheduler import recompute_xp_periods


@pytest.fixture()
def app():
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x",
        SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}},
    )
    db.init_app(app)
    with app.app_context():
        # Postgres has GREATEST; SQLite does not, so register an equivalent.
        event.listen(db.engine, "connect",
                     lambda conn, _rec: conn.create_function("GREATEST", 2, max))
        db.engine.dispose()
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _member(uid, xp1, xp7, xp30):
    m = OfficialMember(telegram_group_id="-100A", telegram_user_id=uid, username=uid,
                       first_name=uid, xp=1000, level=1, xp_1d=xp1, xp_7d=xp7, xp_30d=xp30)
    db.session.add(m)
    return m


def test_rolling_windows_and_untouched_rows(app):
    now = datetime.utcnow()
    with app.app_context():
        fresh = _member("fresh", 0, 0, 0)        # earned XP an hour ago
        aged = _member("aged", 50, 50, 50)       # XP from 3 days ago: out of 1d only
        stale = _member("stale", 70, 70, 70)     # nothing in any window: all to 0
        idle = _member("idle", 0, 0, 0)          # already correct: must not be written
        neg = _member("neg", 5, 5, 5)            # net negative in window: clamps to 0
        db.session.flush()
        db.session.add_all([
            XpEvent(scope="official", member_id=fresh.id, amount=40, reason="m", created_at=now - timedelta(hours=1)),
            XpEvent(scope="official", member_id=aged.id, amount=50, reason="m", created_at=now - timedelta(days=3)),
            XpEvent(scope="official", member_id=neg.id, amount=-30, reason="p", created_at=now - timedelta(hours=2)),
            # a custom-scope event must not leak into official members
            XpEvent(scope="custom", member_id=idle.id, amount=999, reason="m", created_at=now - timedelta(hours=1)),
        ])
        db.session.commit()

        writes = []
        event.listen(db.engine, "after_cursor_execute",
                     lambda conn, cur, stmt, *a: writes.append(cur.rowcount)
                     if stmt.lstrip().upper().startswith("UPDATE OFFICIAL_MEMBERS") else None)

        recompute_xp_periods()
        db.session.expire_all()

        got = {m.telegram_user_id: (m.xp_1d, m.xp_7d, m.xp_30d) for m in OfficialMember.query}
        assert got == {
            "fresh": (40, 40, 40),
            "aged": (0, 50, 50),
            "stale": (0, 0, 0),
            "idle": (0, 0, 0),
            "neg": (0, 0, 0),
        }
        # Rows written: 1d → fresh, aged, stale, neg; 7d/30d → fresh, stale, neg.
        # The old blanket "SET col = 0" wrote all 5 rows 3x plus the sums.
        assert sum(writes) == 4 + 3 + 3

        # A second run with nothing changed writes nothing at all.
        writes.clear()
        recompute_xp_periods()
        assert sum(writes) == 0
