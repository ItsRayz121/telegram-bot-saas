"""Members who join during a raid lockdown are muted only until it ends.

Run from the repo root:  python -m pytest backend/tests/test_raid_join_mute.py
"""
import asyncio
from datetime import datetime, timedelta

from backend.bot_features import raid_guard


class FakeBot:
    def __init__(self):
        self.calls = []

    async def restrict_chat_member(self, **kw):
        self.calls.append(kw)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_join_mute_has_until_date_matching_lockdown():
    raid_guard.deactivate("-100")
    raid_guard.activate("-100", 15)
    bot = FakeBot()
    assert _run(raid_guard.lockdown_joiner(bot, -100, 7, {})) == "mute"
    until = bot.calls[0]["until_date"]
    assert timedelta(minutes=14) < until - datetime.utcnow() <= timedelta(minutes=15, seconds=5)
    raid_guard.deactivate("-100")


def test_emergency_lockdown_mute_lasts_until_its_end():
    end = datetime.utcnow() + timedelta(hours=1)
    settings = {"raid_guard": {"manual_lockdown_until": end.isoformat()}}
    bot = FakeBot()
    assert _run(raid_guard.lockdown_joiner(bot, -200, 8, settings)) == "mute"
    assert abs((bot.calls[0]["until_date"] - end).total_seconds()) < 5
