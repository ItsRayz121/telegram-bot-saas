"""Clickable #channel / @Role / /command mentions in bot posts.

Run from discord-board/backend:  python -m pytest tests/test_mentions.py
"""
import os
import sys
from types import SimpleNamespace as N

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mentions  # noqa: E402

GUILD = N(channels=[N(name="general", id=1), N(name="rules", id=2)],
          roles=[N(name="Mods team", id=10), N(name="Mods", id=11), N(name="@everyone", id=0)])


def setup_function():
    mentions._COMMAND_IDS.clear()
    mentions.remember_commands(0, [N(name="rank", id=99), {"name": "dashboard", "id": "77"}])


def test_known_names_become_mentions_unknown_stay():
    out = mentions.linkify("See #general and #nope, ping @Mods team now, @Mods! use /rank or /missing", GUILD, 0)
    assert out == "See <#1> and #nope, ping <@&10> now, <@&11>! use </rank:99> or /missing"


def test_code_links_existing_mentions_and_everyone_are_untouched():
    text = "`#general` https://x.com/#general <#5> @everyone @here a@Mods.com"
    assert mentions.linkify(text, GUILD, 0) == text


def test_command_helper_and_other_bot_keys():
    assert mentions.command(0, "dashboard") == "</dashboard:77>"
    assert mentions.command(5, "dashboard") == "/dashboard"           # a custom bot has its own ids
    assert mentions.linkify("/rank", GUILD, 5) == "/rank"


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("MENTION_LINKIFY_ENABLED", "0")
    assert mentions.linkify("#general", GUILD, 0) == "#general"
