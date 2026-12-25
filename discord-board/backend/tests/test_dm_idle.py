"""Quiet support chats (dm_idle.py): "End chat" on the newest message only, the question
after a silence, the automatic close, and picking chats up after a restart."""
import asyncio

import pytest

import test_dm_support as t
from test_dm_support import LINKED, FakeAI, db_setup, env  # noqa: F401


@pytest.fixture()
def quick(monkeypatch):
    import dm_idle
    monkeypatch.setattr(dm_idle, "prompt_after", lambda: 0.05)
    monkeypatch.setattr(dm_idle, "close_after", lambda: 0.05)


def ends(ch):
    return [i for i, m in enumerate(ch.sent) if m.view is not None and "End chat" in t.labels(m.view)]


async def _say(ch, text):
    import bot_core
    bot_core._dm_last.clear()
    await t.bot()._handle_official_dm(t.NS(author=t.NS(id=LINKED, name="x"), content=text, channel=ch))


async def _open(ch):
    await t.bot()._official_dm_button(t.Interaction(LINKED, ch), "gz:dm:support")


def _open_chat():
    import dm_support
    return dm_support.open_chat(LINKED)


def test_end_chat_is_on_the_newest_message_only(monkeypatch):
    FakeAI(monkeypatch)
    ch = t.Channel()

    async def go():
        await _open(ch)
        assert ends(ch) == [0]
        await _say(ch, "my bot can't kick")
        assert ends(ch) == [1]
        await _say(ch, "still broken")
        assert ends(ch) == [2]
    asyncio.run(go())


def test_asks_then_closes(monkeypatch, quick):
    FakeAI(monkeypatch)
    ch = t.Channel()

    async def go():
        await _open(ch)
        await asyncio.sleep(1.5)
    asyncio.run(go())
    texts = [m.content for m in ch.sent]
    assert len(texts) == 3
    assert "any more questions" in texts[1] and "closed this chat" in texts[2]
    assert ends(ch) == [] and _open_chat() is None
    assert [s for d, s in t.log(LINKED) if d == "out"][-2:] == ["support_idle_prompt", "support_idle_close"]


def test_a_reply_restarts_the_clock(monkeypatch):
    import dm_idle
    FakeAI(monkeypatch)
    monkeypatch.setattr(dm_idle, "prompt_after", lambda: 30)
    ch = t.Channel()

    async def go():
        await _open(ch)
        first = dm_idle._timers[LINKED]
        await _say(ch, "one more thing")
        await asyncio.sleep(0)
        assert first.cancelled() and dm_idle._timers[LINKED] is not first
        await t.bot()._official_dm_button(t.Interaction(LINKED, ch), "gz:dm:end")
        assert LINKED not in dm_idle._timers
    asyncio.run(go())


def test_kill_switch(monkeypatch, quick):
    FakeAI(monkeypatch)
    monkeypatch.setenv("GUILDIZER_SUPPORT_IDLE_ENABLED", "0")
    ch = t.Channel()

    async def go():
        await _open(ch)
        await asyncio.sleep(0.4)
    asyncio.run(go())
    assert len(ch.sent) == 1 and _open_chat() is not None


def test_resume_after_a_restart(monkeypatch, quick):
    import dm_idle
    FakeAI(monkeypatch)
    ch = t.Channel()

    async def history(limit):
        for m in ():
            yield m
    ch.history = history
    user = t.NS(id=LINKED, dm_channel=ch)

    async def before():
        await _open(ch)
        dm_idle.stop(LINKED)
    asyncio.run(before())

    async def after():
        assert await dm_idle.resume(t.NS(get_user=lambda uid: user)) == 1
        await asyncio.sleep(1.5)
    asyncio.run(after())
    assert "closed this chat" in ch.sent[-1].content and _open_chat() is None


def test_chat_ended_while_the_answer_was_written(monkeypatch):
    import dm_idle
    import dm_support
    FakeAI(monkeypatch)
    ch = t.Channel()
    real = dm_support.ai_reply

    def slow(uid, *a, **k):
        out = real(uid, *a, **k)
        dm_support.end_chat(uid)                   # End chat pressed meanwhile
        return out
    monkeypatch.setattr(dm_support, "ai_reply", slow)

    async def go():
        await _open(ch)
        await _say(ch, "hello?")
        assert LINKED not in dm_idle._timers
    asyncio.run(go())
    assert ends(ch) == []
