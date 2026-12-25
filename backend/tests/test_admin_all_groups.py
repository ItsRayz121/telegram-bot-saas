"""Admin → Groups lists every group a bot runs, official and custom, and opens each one.

Run from the repo root:  python -m pytest backend/tests/test_admin_all_groups.py
"""
import os
from datetime import datetime, timedelta

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("DISABLE_BACKGROUND_THREADS", "1")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend.models import (AuditLog, Bot, CustomBot, FeatureUsageEvent, Group, Member, TelegramGroup, User, db)
from backend.routes.admin import admin_bp
import backend.assistant.hub_models  # noqa: F401


NOW = datetime.utcnow()


@pytest.fixture()
def env(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(admin_bp, url_prefix="/api/admin")
    with app.app_context():
        db.create_all()
        boss = User(email="boss@x.io", full_name="Boss", auth_provider="email", admin_role="super_admin")
        ann = User(email="ann@x.io", full_name="Ann", auth_provider="email")
        db.session.add_all([boss, ann])
        db.session.flush()
        on = Bot(user_id=ann.id, bot_token="x", bot_username="AnnBot", is_active=True)
        off = Bot(user_id=ann.id, bot_token="y", bot_username="OldBot", is_active=False)
        cb = CustomBot(owner_user_id=ann.id, bot_username="annbot", bot_token_encrypted="x")
        db.session.add_all([on, off, cb])
        db.session.flush()
        old = NOW - timedelta(days=60)
        db.session.add_all([
            TelegramGroup(telegram_group_id="-1", title="Official one", bot_status="active", last_activity=NOW,
                          owner_user_id=boss.id, created_at=old, settings={}),
            TelegramGroup(telegram_group_id="-2", title="Linked custom", bot_status="active", owner_user_id=ann.id,
                          linked_via_bot_type="custom", linked_bot_id=cb.id, created_at=old, settings={}),
        ])
        gs = [Group(bot_id=b.id, telegram_group_id=c, group_name=n, chat_type=t, chat_username=u,
                    telegram_member_count=m, created_at=NOW - timedelta(days=d), settings={})
              for b, c, n, t, u, m, d in (
                  (on, "-2", "Linked custom", "supergroup", None, 5, 60),       # also in telegram_groups
                  (on, "-3", "Only custom", "supergroup", "onlycustom", 2000, 2),
                  (off, "-3", "Only custom (old bot)", "supergroup", None, 1, 1),   # same chat, stopped bot
                  (off, "-4", "Stopped", "group", "", 7, 50),
                  (on, "55", "a DM", "private", None, 1, 1))]
        db.session.add_all(gs)
        db.session.flush()
        only = gs[1]
        db.session.add_all([
            Member(group_id=only.id, telegram_user_id="9", last_message_at=NOW - timedelta(hours=1), role="admin"),
            Member(group_id=gs[0].id, telegram_user_id="9", last_message_at=NOW - timedelta(hours=2)),
            FeatureUsageEvent(scope="custom", group_ref=str(only.id), feature="spam", count=4),
            FeatureUsageEvent(scope="official", group_ref="-1", feature="ban", count=1),
            AuditLog(group_id=only.id, action_type="ban", target_username="spammer", reason="ads"),
        ])
        db.session.commit()
        hdr = {"Authorization": "Bearer " + create_access_token(identity=str(boss.id))}
        c = app.test_client()

        def get(path):
            r = c.get("/api/admin" + path, headers=hdr)
            assert r.status_code == 200, r.get_data(as_text=True)
            return r.get_json()
        yield get, c, hdr, ann.id, only.id


def ids(d):
    return [g["telegram_group_id"] for g in d["groups"]]


def test_every_group_once_newest_first(env):
    get, *_ = env
    d = get("/telegram-groups")
    assert d["total"] == 4 and ids(d)[0] == "-3" and sorted(ids(d)) == ["-1", "-2", "-3", "-4"]
    rows = {g["telegram_group_id"]: g for g in d["groups"]}
    assert rows["-3"]["title"] == "Only custom" and rows["-3"]["bot_username"] == "AnnBot"
    assert rows["-3"]["owner_email"] == "ann@x.io" and rows["-3"]["bot_status"] == "active"
    assert rows["-3"]["linked_bot_id"] and rows["-3"]["last_activity"]
    assert rows["-4"]["bot_status"] == "inactive" and rows["-1"]["bot_username"] is None
    assert rows["-2"]["bot_username"] == "annbot" and rows["-2"]["last_activity"]   # seen by the custom bot


def test_paging_and_filters(env):
    get, *_ = env
    first, second = get("/telegram-groups?per_page=3"), get("/telegram-groups?per_page=3&page=2")
    assert first["pages"] == 2 and len(ids(first)) == 3 and len(ids(second)) == 1
    assert not set(ids(first)) & set(ids(second))
    f = lambda q: sorted(ids(get("/telegram-groups?" + q)))
    assert f("bot_type=official") == ["-1"]
    assert f("bot_type=custom") == ["-2", "-3", "-4"]
    assert f("status=active") == ["-1", "-2", "-3"]
    assert f("status=inactive") == ["-4"]
    assert f("status=pending") == []
    assert f("search=only") == ["-3"]
    assert f("visibility=public") == ["-3"]
    assert f("min_members=1000") == ["-3"]
    assert f("recent=1") == ["-3"]
    assert f("health=warning") == ["-4"]


def test_stats_count_both(env):
    s = env[0]("/telegram-groups/stats")["stats"]
    assert (s["total_linked_groups"], s["official_groups"], s["custom_groups"]) == (4, 1, 3)
    assert s["active_groups"] == 3 and s["users_using_bot"] == 2
    assert (s["public_groups"], s["private_groups"], s["bots_running"]) == (1, 3, 2)   # annbot + official


def test_detail_of_a_custom_only_group(env):
    g = env[0]("/telegram-groups/-3/detail")["group"]
    assert g["ownership"]["managed_by_bot"] == "Custom bot @annbot" and g["ownership"]["owner_email"] == "ann@x.io"
    assert g["activity"]["state"] == "working" and g["activity"]["actions_7d"] == 4
    assert g["moderation"]["spam_deleted"] == 4 and g["members"]["tracked_members"] == 1
    assert g["recent_events"][0]["message"] == "spammer · ads"
    assert env[0]("/telegram-groups/-4/detail")["group"]["activity"]["state"] == "off"
    assert env[1].get("/api/admin/telegram-groups/-99/detail", headers=env[2]).status_code == 404


def test_official_bot_left_and_a_custom_bot_runs_it(env):
    get, *_ = env
    tg = TelegramGroup.query.filter_by(telegram_group_id="-1").first()
    tg.bot_status = "removed"
    db.session.commit()
    row = lambda: [g for g in get("/telegram-groups")["groups"] if g["telegram_group_id"] == "-1"]
    assert row()[0]["linked_via_bot_type"] == "official"          # nobody took it over: still listed
    bot = Bot.query.filter_by(bot_username="AnnBot").first()
    db.session.add(Group(bot_id=bot.id, telegram_group_id="-1", group_name="Taken over", chat_type="supergroup",
                         telegram_member_count=9, created_at=NOW, settings={}))
    db.session.commit()
    rows = row()
    assert len(rows) == 1 and rows[0]["linked_via_bot_type"] == "custom" and rows[0]["bot_status"] == "active"
    s = get("/telegram-groups/stats")["stats"]
    assert (s["total_linked_groups"], s["official_groups"], s["custom_groups"], s["removed_groups"]) == (4, 0, 4, 0)
    g = get("/telegram-groups/-1/detail")["group"]
    assert g["source"] == "custom_bot" and g["activity"]["state"] != "off"
    tg.bot_status = "active"                                       # the official bot is back
    db.session.commit()
    assert row()[0]["linked_via_bot_type"] == "official"


def test_detail_of_an_official_group_is_unchanged(env):
    g = env[0]("/telegram-groups/-1/detail")["group"]
    assert g["ownership"]["managed_by_bot"] == "Official Telegizer bot"
    assert g["moderation"]["by_feature"] == {"ban": 1} and g["activity"]["state"] == "working"


def test_names_for_usage_rows_and_user_page(env):
    get, _, _, ann, only = env
    from backend.admin_groups import resolve_refs
    assert resolve_refs([str(only), "-1", "nope", None]) == {
        str(only): {"title": "Only custom", "telegram_group_id": "-3"},
        "-1": {"title": "Official one", "telegram_group_id": "-1"}}
    u = get(f"/users/{ann}")
    owned = (u.get("user") or u)["owned_groups"]
    assert sorted(g["telegram_group_id"] for g in owned) == ["-2", "-3", "-4"]
