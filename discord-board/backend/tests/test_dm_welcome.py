import asyncio

import dm_welcome


def test_first_dm_then_quiet_then_greeting():
    dm_welcome._SEEN.clear()
    assert dm_welcome.should_show(0, 1, "what are my tasks?", now=1000.0)
    assert not dm_welcome.should_show(0, 1, "and notes?", now=1010.0)
    assert dm_welcome.should_show(0, 1, "help", now=1020.0)
    assert dm_welcome.should_show(0, 1, "again", now=1020.0 + 13 * 3600)
    # separate per bot
    assert dm_welcome.should_show(7, 1, "x", now=1030.0)


def test_kill_switch(monkeypatch):
    dm_welcome._SEEN.clear()
    monkeypatch.setenv("DM_WELCOME_ENABLED", "0")
    assert not dm_welcome.should_show(0, 2, "hi", now=1.0)


def test_greeting_detection():
    assert dm_welcome.is_greeting("Hi!")
    assert dm_welcome.is_greeting(" menu ")
    assert not dm_welcome.is_greeting("hi, what are my tasks")


def test_official_card_has_app_links():
    async def build():
        return dm_welcome.official_card(123)
    embed, view = asyncio.run(build())
    assert "official Guildizer bot" in embed.description
    labels = {b.label: b.url for b in view.children}
    assert "client_id=123" in labels["Add to a server"]
    for key in ("Open the app", "My servers", "My bots", "Connect a custom bot",
                "Referrals", "Support", "Connect your Discord"):
        assert labels[key].startswith("http")


def test_official_card_without_app_id_skips_invite():
    async def build():
        return dm_welcome.official_card(None)
    _, view = asyncio.run(build())
    assert "Add to a server" not in {b.label for b in view.children}


def test_custom_card_is_white_label():
    embed, view = dm_welcome.custom_card("Acme Bot", ["A", "B", "C", "D"])
    assert view is None
    text = (embed.title or "") + embed.description
    assert "custom bot" in text and "Acme Bot" in text and "1 more" in text
    assert "guildizer" not in text.lower() and "telegizer" not in text.lower()


def test_official_card_offers_open_in_discord(monkeypatch):
    from onboarding import LAUNCH_ID
    async def build():
        return dm_welcome.official_card(1)
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "1")
    _, view = asyncio.run(build())
    launch = [b for b in view.children if b.label == "Open in Discord"]
    assert launch and launch[0].custom_id == LAUNCH_ID and launch[0].url is None
    monkeypatch.setenv("GUILDIZER_ACTIVITY_ENABLED", "0")
    _, view = asyncio.run(build())
    assert "Open in Discord" not in {b.label for b in view.children}


def test_official_card_opens_the_website():
    async def build():
        return dm_welcome.official_card(5)
    _, view = asyncio.run(build())
    urls = {b.label: b.url for b in view.children}
    assert urls["Open the app"].endswith("/dashboard")
    assert urls["Connect your Discord"].endswith("/guildizer")
