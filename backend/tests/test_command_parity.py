"""Every command the dashboard's command table lists is answered by the bot it lists it for.

Static check on the source: CommandHandler names registered in official_bot.py and bot_manager.py.
Run from the repo root:  python -m pytest backend/tests/test_command_parity.py
"""
import os
import re

from backend import command_table

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Not typed commands: /verify is the verification button's flow.
NOT_TYPED = {"verify"}


def _handled(filename):
    src = open(os.path.join(HERE, filename), encoding="utf-8-sig").read()
    names = set()
    for m in re.finditer(r'CommandHandler\(\s*(\[[^\]]*\]|"[a-z_]+")', src):
        names |= set(re.findall(r'"([a-z_]+)"', m.group(1)))
    return names


def _listed(official):
    rows = command_table.build_table({}, official=official)["commands"]
    return {r["command"].lstrip("/") for r in rows} - NOT_TYPED


def test_official_bot_answers_every_listed_command():
    assert _listed(True) - _handled("official_bot.py") == set()


def test_custom_bots_answer_every_listed_command():
    assert _listed(False) - _handled("bot_manager.py") == set()


def test_custom_bots_dont_list_the_assistant_hub_commands():
    assert not _listed(False) & command_table.OFFICIAL_ONLY
    assert command_table.OFFICIAL_ONLY <= _listed(True)


def test_the_command_menu_is_the_same_on_both_bots_and_every_entry_is_answered():
    from backend.bot_features import bot_ui
    shown = {c.command for f in (bot_ui._private_commands, bot_ui._group_admin_commands) for c in f()}
    assert shown <= _handled("official_bot.py") and shown <= _handled("bot_manager.py")
    for name in ("official_bot.py", "bot_manager.py"):
        assert "apply_scoped_commands(" in open(os.path.join(HERE, name), encoding="utf-8-sig").read()
