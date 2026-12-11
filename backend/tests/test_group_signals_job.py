"""Group signals job: plans without platform AI are skipped quietly, and a failing
group never discards what was computed for the others.

Run from the repo root:  python -m pytest backend/tests/test_group_signals_job.py
"""
import logging
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from flask import Flask

from backend.assistant import ai_key_resolver, group_signal_extractor as job
from backend.models import db, GroupDailySignal, TelegramGroup, User
import backend.assistant.hub_models  # noqa: F401


def test_free_groups_are_quiet_and_others_are_kept(monkeypatch, caplog):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x")
    db.init_app(app)

    def key(user):
        if user.email == "free@x.io":
            raise ai_key_resolver.QuotaExceededError("Platform AI isn't included in the Free plan.")
        if user.email == "broken@x.io":
            raise RuntimeError("boom")
        return {}

    monkeypatch.setattr(ai_key_resolver, "get_workspace_ai_key", key)
    with app.app_context():
        db.create_all()
        for n, email in enumerate(("paid@x.io", "free@x.io", "broken@x.io")):
            u = User(email=email, full_name="U", auth_provider="email")
            db.session.add(u)
            db.session.flush()
            db.session.add(TelegramGroup(telegram_group_id=f"-{n + 1}", title=email, owner_user_id=u.id))
        db.session.commit()
        with caplog.at_level(logging.INFO):
            job.run_extraction()
        assert [s.telegram_group_id for s in GroupDailySignal.query.all()] == ["-1"]
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "-3" in warnings[0]
