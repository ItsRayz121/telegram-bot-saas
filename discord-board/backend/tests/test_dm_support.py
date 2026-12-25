"""The official bot's DMs (dm_support.py + CoreMixin._handle_official_dm): account-aware
card, fixed answers, support chat with capped AI, button clicks, the saved log and the
admin endpoints. Run from discord-board/backend:  python -m pytest tests/test_dm_support.py
Throwaway SQLite; Discord, the AI and Telegizer are faked."""
import asyncio
import itertools
import os
import sys
import tempfile
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "dm.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

LINKED, STRANGER = 9_660_101, 9_660_102
TG = 9_330_101
GUILD = 9_661_001


@pytest.fixture(scope="module", autouse=True)
def db_setup():
    from database import SessionLocal, init_db
    from models import Guild, User, UserGuild
    init_db()
    db = SessionLocal()
    if db.get(User, LINKED) is not None:         # test_dm_idle.py shares these rows
        db.close()
        return
    db.add_all([User(id=LINKED, username="linked", telegizer_user_id=TG, telegizer_link_epoch=0, session_epoch=0),
                User(id=STRANGER, username="stranger")])
    db.add(Guild(id=GUILD, name="Linked's", bot_present=True))
    db.flush()
    db.add(UserGuild(user_id=LINKED, guild_id=GUILD, can_manage=True))
    db.commit()
    db.close()


@pytest.fixture(autouse=True)
def env(monkeypatch):
    import dm_support
    import dm_welcome
    from config import Config
    monkeypatch.setattr(Config, "FRONTEND_URL", "https://telegizer.com")
    monkeypatch.setattr(Config, "BACKEND_URL", "https://guild-api.example")
    monkeypatch.setattr(Config, "BRIDGE_SECRET", "s")
    for k in ("GUILDIZER_SUPPORT_AI_ENABLED", "GUILDIZER_DM_LOG_ENABLED", "GUILDIZER_SUPPORT_AI_PER_CHAT",
              "GUILDIZER_SUPPORT_AI_PER_USER_DAY", "GUILDIZER_SUPPORT_AI_DAILY_CAP", "DM_WELCOME_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    dm_welcome._SEEN.clear()
    dm_support._account_cache.clear()
    monkeypatch.setattr(dm_support, "fetch_account", lambda tg: {
        "first_name": "Ana", "plan": "pro", "referral_link": "https://telegizer.com/r/ABC",
        "referrals_total": 2, "referrals_approved": 1, "referrals_enabled": True,
        "milestones": [{"required": 3, "reward_days": 7, "reached": False},
                       {"required": 10, "reward_days": 30, "reached": False}]})
    import bot_core
    import dm_idle
    bot_core._dm_last.clear()
    dm_idle._timers.clear()
    dm_idle._end_on.clear()
    _wipe()


def _wipe():
    from database import SessionLocal
    from models import SupportChat, SupportMessage
    db = SessionLocal()
    db.query(SupportMessage).delete()
    db.query(SupportChat).delete()
    db.commit()
    db.close()


class FakeAI:
    def __init__(self, monkeypatch, text="Drag the Guildizer role above the others."):
        import ai
        self.calls = []
        monkeypatch.setattr(ai, "is_configured", lambda: True)

        def complete(system, prompt, max_tokens=None, guild_id=None):
            self.calls.append((system, prompt, max_tokens))
            return ai.AIResult(text=text, model="fake", input_tokens=100, output_tokens=20)
        monkeypatch.setattr(ai, "complete", complete)


_ids = itertools.count(1)


def _sent(box, content, kw):
    m = NS(id=next(_ids), content=content, view=None)
    m.__dict__.update(kw)
    box.append(m)
    return m


class Channel:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        return _sent(self.sent, content, kw)

    def get_partial_message(self, mid):
        async def edit(**kw):
            for m in self.sent:
                if m.id == mid:
                    m.view = kw["view"]
        return NS(edit=edit)

    def typing(self):
        class _T:
            async def __aenter__(self_):
                return None

            async def __aexit__(self_, *a):
                return False
        return _T()


def bot():
    import bot_core
    b = NS(application_id=42, custom_bot_id=None, _log_ai=lambda *a: None)
    b._handle_official_dm = lambda m: bot_core.CoreMixin._handle_official_dm(b, m)
    b._answer_official_dm = lambda m, c: bot_core.CoreMixin._answer_official_dm(b, m, c)
    b._official_dm_button = lambda i, c: bot_core.CoreMixin._official_dm_button(b, i, c)
    return b


def dm(uid, text, ch=None):
    import bot_core
    bot_core._dm_last.clear()          # tests send faster than the 2 s flood guard
    ch = ch or Channel()
    asyncio.run(bot()._handle_official_dm(NS(author=NS(id=uid, name="x"), content=text, channel=ch)))
    return ch


class Interaction:
    def __init__(self, uid, channel=None):
        self.user = NS(id=uid, name="x")
        self.channel = channel or Channel()
        self.sent = self.channel.sent
        self.edits = []
        outer = self

        class Resp:
            async def send_message(self_, content=None, **kw):
                _sent(outer.sent, content, kw)

            async def edit_message(self_, **kw):
                outer.edits.append(kw)

            async def defer(self_):
                return None

        class Follow:
            async def send(self_, content=None, **kw):
                return _sent(outer.sent, content, kw)
        self.response, self.followup = Resp(), Follow()


def click(uid, cid, ch=None):
    i = Interaction(uid, ch)
    asyncio.run(bot()._official_dm_button(i, cid))
    return i


def labels(view):
    return [c.label for c in view.children]


def log(uid):
    from database import SessionLocal
    from models import SupportMessage
    db = SessionLocal()
    rows = [(m.direction, m.source) for m in db.query(SupportMessage).filter_by(discord_user_id=uid).order_by(SupportMessage.id)]
    db.close()
    return rows


# ── card ──────────────────────────────────────────────────────────────────────
def test_card_for_someone_not_signed_up():
    import dm_support
    embed, view = asyncio.run(_async(lambda: dm_support.card({"linked": False}, 42)))
    assert labels(view) == ["Sign up with Discord", "Add to a server", "Talk to support"]
    urls = {c.label: c.url for c in view.children}
    assert urls["Sign up with Discord"] == "https://guild-api.example/auth/discord/signin"
    assert "client_id=42" in urls["Add to a server"]
    assert "official Guildizer bot" in embed.description and "agree to the Terms" in embed.footer.text
    assert view.is_finished()                # not kept in memory by discord.py


def test_signup_button_falls_back_without_the_bridge(monkeypatch):
    import dm_support
    from config import Config
    monkeypatch.setattr(Config, "BRIDGE_SECRET", "")
    _, view = asyncio.run(_async(lambda: dm_support.card({"linked": False}, 42)))
    assert view.children[0].url == "https://telegizer.com/register"


def test_card_for_a_linked_account():
    import dm_support
    status = dm_support.account_status(LINKED)
    assert status["linked"] and status["servers"] == 1 and status["first_name"] == "Ana"
    embed, view = asyncio.run(_async(lambda: dm_support.card(status, 42)))
    assert labels(view) == ["My dashboard", "Add to a server", "My custom bot", "Compare plans",
                            "My referral link", "Talk to support"]
    urls = {c.label: c.url for c in view.children}
    assert urls["My dashboard"] == "https://telegizer.com/guildizer"
    assert urls["Add to a server"] == "https://guild-api.example/auth/discord/add"
    assert "Hi Ana" in embed.description and "1 server" in embed.description and "Pro plan" in embed.description
    assert "Sign up" not in " ".join(labels(view))


async def _async(fn):
    return fn()


# ── fixed answers ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,key", [
    ("how much does pro cost?", "price"),
    ("how do I add the bot to my server", "add_bot"),
    ("How can i add guildizer into my server", "add_bot"),
    ("can you invite guildizer to our server", "add_bot"),
    ("can I use my own bot name and avatar", "custom_bot"),
    ("the bot is not working, can't ban anyone", "not_working"),
    ("I want a refund", "refund"),
    ("can I talk to a human", "human"),
    ("what is guildizer", "what"),
])
def test_faq_matches(text, key):
    import dm_support
    assert dm_support.match_faq(text)[0] == key


def test_faq_ignores_unrelated():
    import dm_support
    assert dm_support.match_faq("write me a poem about the sea") is None


# ── message flow ──────────────────────────────────────────────────────────────
def test_first_hi_gets_only_the_card():
    ch = dm(STRANGER, "hi")
    assert len(ch.sent) == 1 and ch.sent[0].embed.title == "Guildizer"
    assert log(STRANGER) == [("in", "user"), ("out", "menu")]


def test_first_question_gets_card_then_answer():
    ch = dm(STRANGER, "how much does it cost")
    assert len(ch.sent) == 2 and ch.sent[1].content.startswith("Guildizer has a free plan")
    assert "See plans" in labels(ch.sent[1].view)


def test_unrelated_message_gets_pointer_with_buttons_and_no_ai(monkeypatch):
    fake = FakeAI(monkeypatch)
    dm(STRANGER, "hi")
    ch = dm(STRANGER, "write me a poem")
    assert ch.sent[0].content.startswith("I'm the official Guildizer bot")
    assert "Sign up with Discord" in labels(ch.sent[0].view)
    assert fake.calls == []
    assert log(STRANGER)[-1] == ("out", "fallback")


def test_thanks_is_short():
    dm(STRANGER, "hi")
    ch = dm(STRANGER, "thanks!")
    assert ch.sent[0].content.startswith("Glad to help")


# ── support chat ──────────────────────────────────────────────────────────────
def test_support_chat_uses_ai_with_history_and_limits(monkeypatch):
    fake = FakeAI(monkeypatch)
    monkeypatch.setenv("GUILDIZER_SUPPORT_AI_PER_CHAT", "2")
    i = click(LINKED, "gz:dm:support")
    assert "talking to Guildizer support" in i.sent[0].content and labels(i.sent[0].view) == ["End chat"]
    ch = dm(LINKED, "my bot can't kick people")
    assert ch.sent[0].content == "Drag the Guildizer role above the others."
    system, prompt, max_tokens = fake.calls[0]
    assert "Plan: pro" in system and "contact" in system and max_tokens == 220
    assert "my bot can't kick people" in prompt
    dm(LINKED, "still broken")
    assert "Support: Drag the Guildizer role" in fake.calls[1][1]          # history is passed
    ch = dm(LINKED, "and now?")                                             # third: over the per-chat cap
    assert "reached my limit" in ch.sent[0].content and len(fake.calls) == 2
    # Chat closed: the next message is handled without AI.
    dm(LINKED, "write me a poem")
    assert len(fake.calls) == 2
    sources = [s for d, s in log(LINKED) if d == "out"]
    assert sources.count("ai") == 2 and "limit" in sources


def test_support_chat_falls_back_to_a_fixed_answer_when_ai_fails(monkeypatch):
    import ai
    monkeypatch.setattr(ai, "is_configured", lambda: True)
    monkeypatch.setattr(ai, "complete", lambda *a, **k: None)
    click(LINKED, "gz:dm:support")
    ch = dm(LINKED, "How can i add guildizer into my server")
    assert "Add to a server" in ch.sent[0].content
    ch = dm(LINKED, "write me a poem")                                      # nothing fixed fits
    import dm_support
    stems = [r.split("{contact}")[0] for r in dm_support.AI_FAILURE_REPLIES]
    assert any(ch.sent[0].content.startswith(stem) for stem in stems)
    assert len(set(stems)) >= 3                                             # varied wording
    sources = [s for d, s in log(LINKED) if d == "out"]
    assert "faq_fallback" in sources and "ai_error" in sources


def test_daily_cap_for_the_whole_bot(monkeypatch):
    fake = FakeAI(monkeypatch)
    monkeypatch.setenv("GUILDIZER_SUPPORT_AI_DAILY_CAP", "0")
    click(LINKED, "gz:dm:support")
    ch = dm(LINKED, "help me")
    assert "reached my limit" in ch.sent[0].content and fake.calls == []


def test_end_chat_button(monkeypatch):
    fake = FakeAI(monkeypatch)
    click(LINKED, "gz:dm:support")
    i = click(LINKED, "gz:dm:end")
    assert i.sent[0].content.startswith("Chat ended") and i.edits == [{"view": None}]
    dm(LINKED, "write me a poem")
    assert fake.calls == []


def test_ai_off_gives_the_contact_page(monkeypatch):
    FakeAI(monkeypatch)
    monkeypatch.setenv("GUILDIZER_SUPPORT_AI_ENABLED", "0")
    i = click(LINKED, "gz:dm:support")
    assert "/contact" in i.sent[0].content


def test_ai_opt_out_is_respected(monkeypatch):
    import privacy
    fake = FakeAI(monkeypatch)
    monkeypatch.setattr(privacy, "is_opted_out", lambda uid: True)
    i = click(LINKED, "gz:dm:support")
    assert "/contact" in i.sent[0].content and fake.calls == []


def test_reply_cleanup():
    import dm_support
    assert dm_support.clean_reply("Support: Great question! Use /dashboard. I hope this helps.") == "Use /dashboard."


# ── referrals ─────────────────────────────────────────────────────────────────
def test_referrals_shown_in_discord():
    i = click(LINKED, "gz:dm:referrals")
    embed = i.sent[0].embed
    assert "https://telegizer.com/r/ABC" in embed.description
    assert "2 to go" in embed.description and "7 days" in embed.description


def test_referrals_for_someone_not_signed_up():
    i = click(STRANGER, "gz:dm:referrals")
    assert "Sign up first" in i.sent[0].content and "Sign up with Discord" in labels(i.sent[0].view)


# ── saving and admin ─────────────────────────────────────────────────────────
def test_logging_kill_switch(monkeypatch):
    monkeypatch.setenv("GUILDIZER_DM_LOG_ENABLED", "0")
    dm(STRANGER, "hi")
    assert log(STRANGER) == []


def test_admin_endpoints(monkeypatch):
    FakeAI(monkeypatch)
    dm(STRANGER, "hi")
    dm(STRANGER, "write me a poem")
    click(LINKED, "gz:dm:support")
    dm(LINKED, "my bot can't kick")
    import admin
    import app as appmod
    monkeypatch.setattr(admin, "is_admin", lambda uid: True)
    import auth
    monkeypatch.setattr(auth, "current_user_id", lambda: 1)
    monkeypatch.setattr(admin, "current_user_id", lambda: 1, raising=False)
    c = appmod.create_app().test_client()
    o = c.get("/api/admin/support/overview?days=7").get_json()
    assert o["people"] == 2 and o["fallbacks"] == 1 and o["ai_replies"] == 1 and o["support_chats"] == 1
    assert o["unanswered"][0]["text"] == "write me a poem"
    p = c.get("/api/admin/support/people").get_json()
    assert {x["discord_user_id"] for x in p["people"]} == {str(LINKED), str(STRANGER)}
    t = c.get(f"/api/admin/support/people/{LINKED}").get_json()
    assert t["user"]["linked"] is True and t["chats"][0]["ai_replies"] == 1
    assert [m["source"] for m in t["messages"]][-2:] == ["user", "ai"]


def test_caps_hold_with_the_dm_log_off(monkeypatch):
    fake = FakeAI(monkeypatch)
    monkeypatch.setenv("GUILDIZER_DM_LOG_ENABLED", "0")
    monkeypatch.setenv("GUILDIZER_SUPPORT_AI_PER_USER_DAY", "1")
    click(LINKED, "gz:dm:support")
    dm(LINKED, "first question")
    click(LINKED, "gz:dm:support")              # a new chat the same day
    ch = dm(LINKED, "second question")
    assert len(fake.calls) == 1 and "reached my limit" in ch.sent[0].content


def test_quick_second_line_is_kept(monkeypatch):
    import bot_core
    FakeAI(monkeypatch)
    click(LINKED, "gz:dm:support")
    ch = Channel()
    asyncio.run(bot()._handle_official_dm(NS(author=NS(id=LINKED, name="x"), content="my bot", channel=ch)))
    asyncio.run(bot()._handle_official_dm(NS(author=NS(id=LINKED, name="x"), content="can't kick", channel=ch)))
    assert len(ch.sent) == 1                                 # one reply
    assert [s for d, s in log(LINKED) if d == "in"][-2:] == ["user", "user"]   # both lines saved
    bot_core._dm_last.clear()


def test_signup_button_follows_the_telegizer_switch(monkeypatch):
    import account_link
    import dm_support
    from config import Config

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"enabled": False}
    calls = []
    monkeypatch.setattr(Config, "TELEGIZER_API_URL", "https://api.example")
    monkeypatch.setattr(account_link.requests, "get", lambda url, **kw: calls.append(url) or R())
    account_link._signin_flag[0] = 0.0                       # drop the test default
    _, view = asyncio.run(_async(lambda: dm_support.card({"linked": False}, 42)))
    assert view.children[0].url == "https://telegizer.com/register"
    assert calls == ["https://api.example/api/auth/discord/config"]
    dm_support.signin_url()
    assert len(calls) == 1                                   # cached


def test_history_keeps_every_turn_with_the_log_off(monkeypatch):
    import dm_support
    monkeypatch.setattr(dm_support, "_history", lambda chat_id: [("in", "earlier"), ("out", "answer")])
    fake = FakeAI(monkeypatch)
    click(LINKED, "gz:dm:support")
    dm(LINKED, "new question")
    assert "Person: earlier" in fake.calls[0][1] and "Support: answer" in fake.calls[0][1]


def test_privacy_delete_removes_the_dm_log(monkeypatch):
    import privacy
    FakeAI(monkeypatch)
    from database import SessionLocal
    from models import BotDm, SupportChat, SupportMessage
    click(STRANGER, "gz:dm:support")
    db = SessionLocal()
    db.add(BotDm(discord_user_id=STRANGER, kind="first_server", dedupe_key=f"t:{STRANGER}"))
    db.commit()
    db.close()
    counts = privacy.delete_user_data(STRANGER)
    assert counts["support_messages"] >= 1 and counts["support_chats"] == 1 and counts["bot_dms"] == 1
    db = SessionLocal()
    try:
        for m in (SupportMessage, SupportChat, BotDm):
            assert db.query(m).filter(m.discord_user_id == STRANGER).count() == 0
    finally:
        db.close()
