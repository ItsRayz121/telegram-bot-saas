"""Notification deep links open the exact sub-tab, and burst-merging never lets an
alert for one group overwrite the unread alert for another.

Run from the repo root:  python -m pytest backend/tests/test_notification_links.py
"""
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask

from backend.models import db, User, UserNotification
import backend.assistant.hub_models  # noqa: F401
from backend import dashboard_links as links


@pytest.fixture()
def app():
    a = Flask(__name__)
    a.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True, SECRET_KEY="x")
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a


def test_links_match_the_frontend_tabs():
    assert links.official_group("-100123", links.REPORTS) == "/groups/-100123?tab=moderation&sub=Reports"
    assert links.custom_group(7, 42, links.NIGHT_MODE) == "/bot/7/group/42?tab=moderation&sub=Behavior"
    assert links.official_group("-1") == "/groups/-1"


def test_alerts_for_different_groups_are_not_merged(app):
    from backend.routes.notifications import create_notification
    u = User(email="a@x.io", full_name="A", auth_provider="email")
    db.session.add(u)
    db.session.commit()
    create_notification(u.id, "report", "Report in A", "x", {"group_id": "-1", "url": "/groups/-1"})
    create_notification(u.id, "report", "Report in B", "y", {"group_id": "-2", "url": "/groups/-2"})
    assert sorted(n.title for n in UserNotification.query.all()) == ["Report in A", "Report in B"]
    # Same group within the window: merged into one (no second buzz).
    create_notification(u.id, "report", "Report in A again", "z", {"group_id": "-1", "url": "/groups/-1"})
    assert UserNotification.query.count() == 2
