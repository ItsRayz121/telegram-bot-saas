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


def test_plain_text_never_turns_roles_into_pings():
    out = mentions.linkify("Ask @Mods in #general", GUILD, 0, roles=False)
    assert out == "Ask @Mods in <#1>"


def test_welcome_render_does_not_ping_roles():
    import settings as settings_mod
    member = N(mention="<@5>", name="m", display_name="m", id=5, guild=GUILD)
    text = settings_mod.render_message("Hi {user}, ask @Mods in #rules", member=member,
                                       guild=N(name="G", member_count=3, **vars(GUILD)))
    assert "<@&" not in text and "<#2>" in text


def test_channels_with_emoji_in_their_name():
    guild = N(channels=[N(name="✅・verify-first", id=1), N(name="📢│announcements", id=2), N(name="𝗿𝘂𝗹𝗲𝘀", id=3),
                        N(name="💬-chat", id=4), N(name="🎮-chat", id=5), N(name="general", id=6)], roles=[])
    out = mentions.linkify("Go to #verify-first, then **#announcements** and #rules. Or #✅・verify-first!", guild)
    assert out == "Go to <#1>, then **<#2>** and <#3>. Or <#1>!"
    assert mentions.linkify("#chat", guild) == "#chat"                    # two channels fit: never guess
    assert mentions.linkify("#💬-chat #general👋 (#general)", guild) == "<#4> <#6>👋 (<#6>)"
    assert mentions.linkify("#1 pick, # Rules, a#general", guild) == "#1 pick, # Rules, a#general"
