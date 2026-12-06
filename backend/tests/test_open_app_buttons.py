"""Bot buttons open the Telegizer Mini App, not a logged-out website tab.

Run from the repo root:  python -m pytest backend/tests/test_open_app_buttons.py
"""
import asyncio
import os
import re
from pathlib import Path

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-with-enough-length-1234")
os.environ.setdefault("ENCRYPTION_KEY", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmE=")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from telegram import MenuButtonCommands, MenuButtonWebApp

from backend.bot_features import bot_ui

BACKEND = Path(__file__).resolve().parents[1]
# Codes MiniApp.resolveStartDestination understands.
KNOWN_CODES = {"dashboard", "settings", "mygroups", "mybots", "connectbot", "referral",
               "tasks", "workspace", "automations", "billing", "echo"}


class _Bot:
    def __init__(self):
        self.calls = []

    async def set_chat_menu_button(self, menu_button=None):
        self.calls.append(menu_button)


def _menu(mode):
    bot = _Bot()
    asyncio.run(bot_ui.apply_menu_button(bot, "https://telegizer.com/", mode))
    return bot.calls


def test_menu_button_defaults_to_open_app_on_the_mini_app():
    (btn,) = _menu("app")
    assert isinstance(btn, MenuButtonWebApp)
    assert btn.text == "Open App"
    assert btn.web_app.url == "https://telegizer.com/mini-app"


def test_menu_button_can_be_plain_commands_or_left_alone():
    (btn,) = _menu("commands")
    assert isinstance(btn, MenuButtonCommands)
    assert _menu("off") == []


def test_official_app_link_uses_the_main_mini_app():
    from backend import official_bot as ob
    assert ob._app_link("mygroups") == f"https://t.me/{ob._bot_username()}?startapp=mygroups"


def test_no_open_dashboard_button_left_in_the_bots():
    for f in ("official_bot.py", "bot_manager.py"):
        src = (BACKEND / f).read_text(encoding="utf-8")
        assert not re.search(r'InlineKeyboardButton\(\s*"[^"]*Open Dashboard', src), f


def test_every_app_link_code_is_one_the_mini_app_routes():
    src = (BACKEND / "official_bot.py").read_text(encoding="utf-8")
    codes = set(re.findall(r"_app_link\(['\"]([\w-]+)['\"]\)", src))
    assert codes and codes <= KNOWN_CODES, codes - KNOWN_CODES
