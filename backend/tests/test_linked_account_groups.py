"""Settings > Connections: each linked Telegram account lists the groups it added.

Run from the repo root:  python -m pytest backend/tests/test_linked_account_groups.py
"""
import os

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from backend.models import db, User, TelegramGroup, UserTelegramAccount, BotEvent
import backend.assistant.hub_models  # noqa: F401
from backend.routes.settings import settings_bp


def test_groups_are_split_by_the_account_that_added_the_bot():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", JWT_SECRET_KEY=os.environ["JWT_SECRET_KEY"],
                      JWT_TOKEN_LOCATION=["headers"], TESTING=True, SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False}})
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(settings_bp)
    with app.app_context():
        db.create_all()
        u = User(email="o@x.io", full_name="Owner", auth_provider="email",
                 telegram_user_id="111", telegram_username="main", telegram_first_name="Main")
        stranger = User(email="s@x.io", full_name="Other", auth_provider="email")
        db.session.add_all([u, stranger])
        db.session.flush()
        db.session.add(UserTelegramAccount(user_id=u.id, telegram_user_id="222", telegram_first_name="Alt"))
        for gid, title, owner in (("-1", "Alpha", u.id), ("-2", "Beta", u.id), ("-3", "Gamma", u.id),
                                  ("-4", "Theirs", stranger.id)):
            db.session.add(TelegramGroup(telegram_group_id=gid, title=title, owner_user_id=owner))
        db.session.flush()
        db.session.add_all([
            BotEvent(telegram_group_id="-1", event_type="bot_added", metadata_={"added_by_telegram_id": "111"}),
            BotEvent(telegram_group_id="-2", event_type="bot_added", metadata_={"added_by_telegram_id": "222"}),
            BotEvent(telegram_group_id="-4", event_type="bot_added", metadata_={"added_by_telegram_id": "111"}),
        ])
        db.session.commit()
        hdr = {"Authorization": "Bearer " + create_access_token(identity=str(u.id))}

    d = app.test_client().get("/api/account/telegram-accounts", headers=hdr).get_json()
    by_id = {a["telegram_user_id"]: [g["title"] for g in a["groups"]] for a in d["accounts"]}
    assert by_id == {"111": ["Alpha"], "222": ["Beta"]}
    assert [g["title"] for g in d["other_groups"]] == ["Gamma"]      # no record of who added it
