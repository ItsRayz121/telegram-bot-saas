"""In-Discord entry points: welcome message on join, /dashboard, "Open in Discord".
Run from discord-board/backend:  python -m pytest tests/test_onboarding.py
Discord is never contacted (guilds, channels and the HTTP client are faked)."""
import asyncio
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import pytest  # noqa: E402

import onboarding  # noqa: E402
from config import Config  # noqa: E402

GID = 4242


class Chan:
    def __init__(self, cid, position, can_send=True, fail=False):
        self.id, self.position, self._can, self._fail = cid, position, can_send, fail
        self.sent = []

    def permissions_for(self, member):
        return NS(send_messages=self._can, embed_links=self._can, view_channel=self._can)

    async def send(self, **kw):
        if self._fail:
            raise discord.HTTPException(NS(status=403, reason="Forbidden"), "Missing Access")
        self.sent.append(kw)


def guild(system=None, texts=()):
    return NS(id=GID, name="Pixel Club", system_channel=system, me=object(), text_channels=list(texts))


@pytest.fixture(autouse=True)
def frontend(monkeypatch):
    monkeypatch.setattr(Config, "FRONTEND_URL", "https://telegizer.com")
    monkeypatch.setattr(Config, "GUILDIZER_FRONTEND_PATH", "/guildizer")


def test_dashboard_url():
    assert onboarding.dashboard_url(GID) == "https://telegizer.com/guildizer/servers/4242"


def test_pick_system_channel_when_sendable():
    sysc = Chan(1, 5)
    assert onboarding.pick_welcome_channel(guild(sysc, [Chan(2, 0)])) is sysc


def test_pick_first_sendable_text_channel_when_system_blocked():
    blocked, a, b = Chan(1, 0, can_send=False), Chan(2, 3), Chan(3, 1)
    assert onboarding.pick_welcome_channel(guild(blocked, [a, b, blocked])) is b


def test_pick_none_when_nothing_sendable():
    assert onboarding.pick_welcome_channel(guild(None, [Chan(2, 0, can_send=False)])) is None


def _buttons(view):
    # A DynamicItem (persistent button) wraps the real Button as `.item`.
    items = [getattr(i, "item", i) for i in view.children]
    return [(i.label, i.url, i.custom_id) for i in items]


def test_view_web_only_when_activity_off(monkeypatch):
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "0")

    async def run():
        return _buttons(onboarding.build_view(GID))
    btns = asyncio.run(run())
    assert len(btns) == 1
    assert btns[0][1] == "https://telegizer.com/guildizer/servers/4242"


def test_view_adds_launch_button_when_activity_on(monkeypatch):
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "1")

    async def run():
        return _buttons(onboarding.build_view(GID))
    btns = asyncio.run(run())
    assert len(btns) == 2
    assert btns[0][2] == "gz:launch" and btns[0][1] is None
    assert btns[1][1].endswith("/guildizer/servers/4242")


def test_expired_dashboard_reply_keeps_launch_handler(monkeypatch):
    # discord.py times out ephemeral views after 15 min and, if the view holds a
    # DynamicItem, un-registers that item's pattern for the whole bot. The sent
    # view must therefore hold a plain button with the same custom_id.
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "1")
    from discord.ui.view import ViewStore

    async def run():
        store = ViewStore(NS())
        store.add_dynamic_items(onboarding.LaunchActivityButton)
        view = onboarding.build_view(GID)
        store.add_view(view, message_id=None)
        store.remove_view(view)            # what the 15-minute timeout does
        return store._dynamic_items, view
    items, view = asyncio.run(run())
    assert onboarding.LaunchActivityButton.__discord_ui_compiled_template__ in items
    assert not any(isinstance(i, discord.ui.DynamicItem) for i in view.children)


def test_welcome_posts_once_to_picked_channel(monkeypatch):
    monkeypatch.setenv("GUILDIZER_WELCOME_ENABLED", "1")
    sysc = Chan(1, 0)
    client = NS(custom_bot_id=None)
    asyncio.run(onboarding.send_welcome(client, guild(sysc)))
    assert len(sysc.sent) == 1
    assert "Pixel Club" in sysc.sent[0]["embed"].title
    assert "/dashboard" in sysc.sent[0]["embed"].description


def test_welcome_skipped_when_switch_off(monkeypatch):
    monkeypatch.setenv("GUILDIZER_WELCOME_ENABLED", "0")
    sysc = Chan(1, 0)
    asyncio.run(onboarding.send_welcome(NS(custom_bot_id=None), guild(sysc)))
    assert sysc.sent == []


def test_welcome_skipped_for_custom_bots(monkeypatch):
    monkeypatch.setenv("GUILDIZER_WELCOME_ENABLED", "1")
    sysc = Chan(1, 0)
    asyncio.run(onboarding.send_welcome(NS(custom_bot_id=7), guild(sysc)))
    assert sysc.sent == []


def test_welcome_send_failure_is_swallowed(monkeypatch):
    monkeypatch.setenv("GUILDIZER_WELCOME_ENABLED", "1")
    # Must not raise: the join sync around it has to finish.
    asyncio.run(onboarding.send_welcome(NS(custom_bot_id=None), guild(Chan(1, 0, fail=True))))


class FakeResponse:
    def __init__(self):
        self.messages = []

    async def send_message(self, content=None, **kw):
        self.messages.append((content, kw))


def _interaction():
    calls = []

    class HTTP:
        async def request(self, route, **kw):
            calls.append((route.method, route.path, route.url, kw))

    return NS(id=555, token="tok", response=FakeResponse(), _state=NS(http=HTTP())), calls


def test_launch_button_sends_launch_activity_callback(monkeypatch):
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "1")

    async def run():
        inter, calls = _interaction()
        await onboarding.launch_activity(inter)
        return inter, calls
    inter, calls = asyncio.run(run())
    assert len(calls) == 1
    method, path, url, kw = calls[0]
    assert method == "POST" and url.endswith("/interactions/555/tok/callback")
    assert kw["json"] == {"type": 12}
    assert inter.response.messages == []


def test_launch_rejected_by_discord_falls_back_to_web_link(monkeypatch):
    # e.g. Activities not enabled in the Developer Portal yet, or an old client.
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "1")

    async def run():
        inter, _ = _interaction()

        class HTTP:
            async def request(self, route, **kw):
                raise discord.HTTPException(NS(status=400, reason="Bad Request"), "Cannot launch")
        inter._state.http = HTTP()
        inter.guild_id = GID
        await onboarding.launch_activity(inter)
        return inter
    inter = asyncio.run(run())
    content, kw = inter.response.messages[0]
    assert kw.get("ephemeral") is True
    assert "/guildizer/servers/4242" in content


def test_switches_default_on(monkeypatch):
    monkeypatch.delenv("GUILDIZER_ACTIVITY_ENABLED", raising=False)
    monkeypatch.delenv("GUILDIZER_WELCOME_ENABLED", raising=False)
    assert Config.activity_enabled() is True and Config.welcome_enabled() is True


def test_launch_button_when_switched_off_explains(monkeypatch):
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "0")

    async def run():
        inter, calls = _interaction()
        await onboarding.launch_activity(inter)
        return inter, calls
    inter, calls = asyncio.run(run())
    assert calls == []
    content, kw = inter.response.messages[0]
    assert kw.get("ephemeral") is True and "web" in content.lower()


def test_dashboard_name_is_reserved():
    # A server's custom /dashboard would shadow the built-in (guild commands win).
    import settings_api
    assert "dashboard" in settings_api._RESERVED
