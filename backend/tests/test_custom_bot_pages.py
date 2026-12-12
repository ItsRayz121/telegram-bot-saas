"""A group run by a custom bot has rows in both systems; the dashboard must open the page whose
settings the bot really reads (bot_links.custom_pages).

Run from the repo root:  python -m pytest backend/tests/test_custom_bot_pages.py
"""
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend.models import db, Bot, CustomBot, Group, TelegramGroup, User
import backend.assistant.hub_models  # noqa: F401
from backend.routes.official_settings import official_settings_bp
from backend.routes.telegram_groups import tg_groups_bp


@pytest.fixture()
def env():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(tg_groups_bp)
    app.register_blueprint(official_settings_bp)
    with app.app_context():
        db.create_all()
        me, other = User(email="o@x.io", full_name="O", auth_provider="email"), User(email="s@x.io", full_name="S", auth_provider="email")
        db.session.add_all([me, other])
        db.session.flush()
        cb = CustomBot(owner_user_id=me.id, bot_name="Mine", bot_username="My_Bot", bot_token_encrypted="x")
        bots = [Bot(user_id=me.id, bot_token="a", bot_username="old_bot", is_active=False),
                Bot(user_id=me.id, bot_token="b", bot_username="my_bot", is_active=True),
                Bot(user_id=other.id, bot_token="c", bot_username="their_bot", is_active=True)]
        db.session.add_all([cb, *bots])
        db.session.flush()

        def tg(chat, kind, linked=None):
            db.session.add(TelegramGroup(telegram_group_id=chat, title=chat, username="pub", owner_user_id=me.id, bot_status="active",
                                         linked_via_bot_type=kind, linked_bot_id=linked, group_context="group_management"))
        tg("-1", "custom", cb.id)       # known to the old bot, the linked one and a stranger's
        tg("-2", "official")            # the official bot runs it, whatever else is in there
        tg("-3", "custom", cb.id)       # only a stranger's bot has a row: never link to their page
        rows = {}
        for chat, bot in (("-1", 0), ("-1", 2), ("-1", 1), ("-2", 1), ("-3", 2)):
            rows[chat, bot] = Group(bot_id=bots[bot].id, telegram_group_id=chat, group_name=chat)
            db.session.add(rows[chat, bot])
        db.session.commit()
        page = {"bot_id": bots[1].id, "group_id": rows["-1", 1].id, "bot_username": "my_bot"}
        yield app.test_client(), {"Authorization": "Bearer " + create_access_token(identity=str(me.id))}, page


def test_list_points_to_the_page_the_bot_reads(env):
    client, hdr, page = env
    groups = {g["telegram_group_id"]: g for g in client.get("/api/telegram-groups", headers=hdr).get_json()["groups"]}
    assert groups["-1"]["custom_page"] == page
    assert groups["-2"]["custom_page"] is None and groups["-3"]["custom_page"] is None


def test_the_official_page_says_where_to_go(env):
    client, hdr, page = env
    assert client.get("/api/telegram-groups/-1", headers=hdr).get_json()["group"]["custom_page"] == page
    assert client.get("/api/official-groups/-1/settings", headers=hdr).get_json()["group"]["custom_page"] == page
    assert client.get("/api/official-groups/-2/settings", headers=hdr).get_json()["group"]["custom_page"] is None
