"""Keep command routing and cleanup scoped to one bot, without fetching the entire chat."""
import asyncio
from types import SimpleNamespace as NS

from flask import Flask

from backend import command_cleanup as cc
from backend.models import db, Group, TelegramGroup


def test_gate_checks_status_topics_and_roles_in_one_read(monkeypatch):
    calls = []
    def settings(chat_id, bot):
        calls.append(chat_id)
        return {}
    monkeypatch.setattr(cc, "_settings_for_chat", settings)
    msg = NS(chat=NS(type="group", id=24), text="/help", get_bot=lambda: None)
    assert not asyncio.run(cc._gated(NS(effective_message=msg)))
    assert calls == [24]


def test_only_command_settings_cross_the_wire(monkeypatch):
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    db.init_app(app)
    monkeypatch.setitem(cc._state, "app", app)
    monkeypatch.setitem(cc._state, "identity", {"custom": 9})
    monkeypatch.setattr(cc, "_bot_ref", lambda bot: bot)
    with app.app_context():
        Group.__table__.create(db.engine)
        TelegramGroup.__table__.create(db.engine)
        common = {"command_routing": {"commands": {"/help": {"roles": ["admins"]}}},
                  "auto_clean": {"delete_commands": True}, "command_table": {"help": {"enabled": False}}}
        heavy = {"topics": ["x" * 180000]}
        db.session.add(TelegramGroup(telegram_group_id="42", title="Official", settings={**common, **heavy}))
        db.session.add(Group(telegram_group_id="42", bot_id=9, settings={**heavy, "auto_clean": {"seconds": 2}}))
        db.session.add(Group(telegram_group_id="43", bot_id=9, settings=common))
        db.session.commit()
        assert cc._settings_for_chat(42) == common
        assert cc._settings_for_chat(42, "custom") == {"auto_clean": {"seconds": 2}}
        assert cc._settings_for_chat(43) == common
        assert not cc._settings_for_chat(44)
