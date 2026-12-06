"""/privacy: summary, delete (own data gone, server safety records kept), AI opt-out.

Run from discord-board/backend:  python -m pytest tests/test_privacy.py
"""
import os
import sys
import tempfile

_DB = os.path.join(tempfile.mkdtemp(), "privacy.db")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

ME, OTHER, G1, G2 = 111, 222, 9001, 9002


@pytest.fixture(autouse=True)
def _init(monkeypatch):
    monkeypatch.delenv("GUILDIZER_AI_OPTOUT_ENABLED", raising=False)
    monkeypatch.delenv("GUILDIZER_PRIVACY_DELETE_ENABLED", raising=False)
    from database import SessionLocal, init_db
    from models import (AIOptOut, AITokenUsage, Member, MemberWarning, Note, Reminder,
                        SocialIdentity, Task, XpEvent, XpMonthly)
    import privacy
    init_db()
    privacy._optout_cache.clear()
    db = SessionLocal()
    for m in (AIOptOut, AITokenUsage, Member, MemberWarning, Note, Reminder,
              SocialIdentity, Task, XpEvent, XpMonthly):
        db.query(m).delete()
    from datetime import datetime, timedelta
    for uid in (ME, OTHER):
        db.add(Member(guild_id=G1, user_id=uid, username="u", xp=120, level=2,
                      messages=30, wallet="0xabc"))
        db.add(Member(guild_id=G2, user_id=uid, username="u", xp=5, level=1, messages=1))
        db.add(XpEvent(guild_id=G1, user_id=uid, amount=10, reason="message"))
        db.add(XpMonthly(guild_id=G1, user_id=uid, period="2026-11", total_xp=10, event_count=1))
        db.add(Note(user_id=uid, content="n"))
        db.add(Reminder(user_id=uid, text="r", due_at=datetime.utcnow() + timedelta(hours=1)))
        db.add(Task(user_id=uid, text="t"))
        db.add(SocialIdentity(user_id=uid, handle="h%d" % uid, handle_lc="h%d" % uid))
        db.add(MemberWarning(guild_id=G1, user_id=uid, reason="spam"))
        db.add(AITokenUsage(guild_id=G1, user_id=uid, model="m", input_tokens=1, output_tokens=1))
    db.commit()
    db.close()
    SessionLocal.remove()


def test_summary_counts_here_and_everywhere():
    import privacy
    s = privacy.summary(ME, G1)
    assert (s["notes"], s["reminders"], s["tasks"]) == (1, 1, 1)
    assert s["x_handle"] is True
    assert s["servers_with_xp"] == 2 and s["wallets"] == 1
    assert s["ai_opted_out"] is False
    assert s["here"]["xp"] == 120 and s["here"]["warnings"] == 1
    assert privacy.summary(ME, None)["here"] is None      # DMs: no server section


def test_delete_removes_own_data_keeps_safety_records_and_other_users():
    import privacy
    from database import SessionLocal
    from models import AITokenUsage, Member, MemberWarning, XpEvent
    counts = privacy.delete_user_data(ME)
    assert counts["servers"] == 2 and counts["notes"] == 1 and counts["ai_usage_unlinked"] == 1
    s = privacy.summary(ME, G1)
    assert (s["notes"], s["reminders"], s["tasks"], s["servers_with_xp"], s["wallets"]) == (0, 0, 0, 0, 0)
    assert s["x_handle"] is False
    assert s["here"]["warnings"] == 1                      # kept: the server's safety record
    db = SessionLocal()
    try:
        assert db.query(MemberWarning).filter_by(user_id=ME).count() == 1
        assert db.query(XpEvent).filter_by(user_id=ME).count() == 0
        assert db.query(AITokenUsage).filter_by(user_id=ME).count() == 0
        assert db.query(AITokenUsage).filter(AITokenUsage.user_id.is_(None)).count() == 1  # cost row stays
        assert db.query(Member).filter_by(user_id=OTHER).count() == 2   # someone else untouched
    finally:
        db.close()
        SessionLocal.remove()
    assert privacy.summary(OTHER, G1)["notes"] == 1


def test_opt_out_toggle_and_kill_switch(monkeypatch):
    import privacy
    assert privacy.is_opted_out(ME) is False
    assert privacy.set_opt_out(ME, True) is True
    assert privacy.is_opted_out(ME) is True
    assert privacy.summary(ME, None)["ai_opted_out"] is True
    assert privacy.is_opted_out(OTHER) is False
    monkeypatch.setenv("GUILDIZER_AI_OPTOUT_ENABLED", "0")
    assert privacy.is_opted_out(ME) is False               # switch off: not honoured, choice kept
    monkeypatch.delenv("GUILDIZER_AI_OPTOUT_ENABLED")
    assert privacy.is_opted_out(ME) is True
    privacy.set_opt_out(ME, False)
    privacy._optout_cache.clear()                          # read from the database, not the cache
    assert privacy.is_opted_out(ME) is False


def test_opt_out_survives_delete():
    import privacy
    privacy.set_opt_out(ME, True)
    privacy.delete_user_data(ME)
    privacy._optout_cache.clear()
    assert privacy.is_opted_out(ME) is True


def test_message_text_mentions_the_essentials():
    import privacy
    import privacy_command
    text = privacy_command.build_text(privacy.summary(ME, G1))
    assert "Level 2" in text and "Warnings: 1" in text and "/privacy#guildizer" in text
    assert len(text) < 2000                                # Discord message limit


def test_delete_button_follows_kill_switch(monkeypatch):
    import asyncio
    import privacy_command

    def labels():
        async def run():
            return [(c.label, c.url) for c in privacy_command.PrivacyView(ME, False).children]
        return asyncio.run(run())

    on = labels()
    assert ("Delete my data", None) in on
    monkeypatch.setenv("GUILDIZER_PRIVACY_DELETE_ENABLED", "0")
    off = labels()
    assert all(label != "Delete my data" for label, _ in off)
    assert any(url and url.endswith("/contact") for _, url in off)


def test_toggle_label_says_what_the_next_press_does():
    import asyncio
    import privacy_command

    async def build():
        return privacy_command.PrivacyView(ME, False), privacy_command.PrivacyView(ME, True)
    off_view, on_view = asyncio.run(build())
    assert off_view.toggle.label.startswith("Stop the AI")
    assert on_view.toggle.label == "Turn the AI assistant back on"
