"""Messages that start with "/": a custom bot answers its group's own commands, and a link
behind a slash no longer gets past AutoMod on either bot type."""
import asyncio
import inspect
import os
from datetime import datetime, timezone
from types import SimpleNamespace as NS

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from flask import Flask
from sqlalchemy.pool import StaticPool
from telegram import Chat, Message, MessageEntity, Update, User
from telegram.error import BadRequest
from telegram.ext import MessageHandler, filters

from backend import command_cleanup, official_bot
from backend.bot_features.moderation import _event_log, command_has_link
from backend.bot_manager import BotInstance
from backend.models import Bot, BotGroupCommand, Group, TelegramGroup, User as Owner, db
import backend.assistant.hub_models  # noqa: F401

LINKS = {"enabled": True, "external_links": {"enabled": True, "action": "delete"}}


def _update(text):
    first = text.split()[0]
    entities = [MessageEntity("bot_command", 0, len(first))]
    at = text.find("http")
    if at >= 0:
        entities.append(MessageEntity("url", at, len(text) - at))
    msg = Message(message_id=1, date=datetime.now(timezone.utc), chat=Chat(-100, "supergroup", title="G"),
                  from_user=User(7, "Sam", False), text=text, entities=entities)
    return Update(1, message=msg)


@pytest.fixture
def env(monkeypatch):
    _event_log.clear()
    monkeypatch.delenv("AUTOMOD_COMMAND_LINKS", raising=False)
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", SECRET_KEY="x",
                      SQLALCHEMY_ENGINE_OPTIONS={"poolclass": StaticPool, "connect_args": {"check_same_thread": False}})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        owner = Owner(email="a@x.io", full_name="a", auth_provider="email")
        db.session.add(owner)
        db.session.flush()
        bot = Bot(user_id=owner.id, bot_username="my_bot", bot_token="x", is_active=True)
        db.session.add(bot)
        db.session.flush()
        group = Group(bot_id=bot.id, telegram_group_id="-100", group_name="G", settings={"automod": LINKS})
        db.session.add_all([group, TelegramGroup(telegram_group_id="-100", title="G", settings={"automod": LINKS})])
        db.session.flush()
        db.session.add_all([
            BotGroupCommand(group_id=group.id, command="rules", response_text="Be *kind", response_type="markdown",
                            buttons=[[{"text": "More", "url": "https://x.io"}, {"text": "no url"}]]),
            BotGroupCommand(group_id=group.id, command="old", response_text="x", enabled=False)])
        db.session.commit()
        e = NS(app=app, group=NS(id=group.id, settings=group.settings), sent=[], checked=[], bad_markdown=False, gated=False)

    async def reply(self, text, parse_mode=None, reply_markup=None, **kw):
        if parse_mode and e.bad_markdown:
            raise BadRequest("can't parse entities")
        e.sent.append((text, parse_mode, reply_markup))
    monkeypatch.setattr(Message, "reply_text", reply)

    async def gated(update):
        return e.gated
    monkeypatch.setattr(command_cleanup, "_gated", gated)

    async def get_group(*a, **k):
        return e.group

    class Mod:
        async def check_automod(self, bot, message, group, edited=False):
            e.checked.append((message.text, edited))
    e.me = NS(bot_id=1, app_context=app, moderation=Mod(), _get_or_create_group=get_group)
    e.ctx = NS(bot=NS(username="My_Bot"), bot_data={"flask_app": app})
    e.run = lambda fn, text: asyncio.run(fn(e.me, _update(text), e.ctx))
    return e


def test_custom_bot_answers_its_own_commands(env):
    run = BotInstance.handle_custom_command
    for text in ("/rules", "/RULES@my_bot now"):
        env.run(run, text)
    assert [t for t, *_ in env.sent] == ["Be *kind"] * 2 and env.sent[0][1] == "Markdown"
    assert [b.text for b in env.sent[0][2].inline_keyboard[0]] == ["More"]
    for text in ("/rules@other_bot", "/old", "/unknown"):
        env.run(run, text)
    assert len(env.sent) == 2
    env.bad_markdown = True
    env.run(run, "/rules")
    assert env.sent[-1][:2] == ("Be *kind", None)                    # plain text instead of silence
    env.gated = True
    env.run(run, "/rules")
    assert len(env.sent) == 3


def test_the_handlers_really_get_commands():
    """handle_message is registered without commands, which is why custom commands never ran."""
    group = filters.ChatType.GROUP | filters.ChatType.SUPERGROUP
    assert not MessageHandler(group & ~filters.COMMAND, None).check_update(_update("/rules"))
    assert MessageHandler(group & filters.COMMAND & filters.UpdateType.MESSAGE, None).check_update(_update("/rules"))
    src = inspect.getsource(BotInstance)
    custom, built_in = src.index("self.handle_custom_command))"), src.index('CommandHandler("mywallet"')
    assert custom > built_in                                         # last in its group: built-ins win
    assert "filters.UpdateType.MESSAGE, self.handle_command_links" in src
    assert "on_command_links,\n" in inspect.getsource(official_bot)


@pytest.mark.parametrize("text,hit", [("/x join https://scam.example", True), ("/start https://scam.example", True), ("/price btc", False)])
def test_link_behind_a_slash_is_checked(env, monkeypatch, text, hit):
    removed = []

    async def execute(bot, m, gid, app, rule, action, **kw):
        removed.append((rule, action))

    async def member(*a, **k):
        return NS(status="member")
    monkeypatch.setattr(official_bot, "_automod_execute", execute)
    env.ctx.bot.get_chat_member = member
    asyncio.run(official_bot.on_command_links(_update(text), env.ctx))
    assert removed == ([("external_links", "delete")] if hit else [])
    env.run(BotInstance.handle_command_links, text)
    assert env.checked == ([(text, True)] if hit else [])            # content rules only, no flood counting
    monkeypatch.setenv("AUTOMOD_COMMAND_LINKS", "0")
    assert command_has_link(_update(text).message) is False
