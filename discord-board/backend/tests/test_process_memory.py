"""Import real process entry points separately without opening a gateway or using production data."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("entry,unneeded", [("app", ("discord", "aiohttp")), ("bot", ("flask",))])
def test_service_import_boundary(entry, unneeded):
    script = f"""
import sys
import {entry}
for name in {unneeded!r}:
    assert name not in sys.modules, name
if '{entry}' == 'app':
    assert app.app.test_client().get('/health').status_code == 200
    import giveaways, quizzes, rewards, spam_list, suggestions, birthdays, role_apps, appeals
    assert giveaways._plain("**prize**") == r"\\*\\*prize\\*\\*"
    assert "discord" not in sys.modules
    assert giveaways.GiveawayButton is giveaways.GiveawayButton
    assert appeals.AppealButton.LABEL
    assert suggestions.VoteButton and quizzes.QuizButton and rewards.ShopButton and rewards.BuyButton
    from social_alerts import AlertError
    assert all(error is AlertError for error in (giveaways.GiveawayError, quizzes.QuizError,
                                                rewards.RewardError, spam_list.SpamListError))
else:
    assert bot.client.tree.get_commands()
"""
    subprocess.run([sys.executable, "-c", script], check=True, cwd=Path(__file__).resolve().parents[1],
                   env={**os.environ, "DATABASE_URL": "sqlite://", "DISCORD_BOT_TOKEN": ""})



def test_rest_markdown_matches_discord():
    from discord.utils import escape_markdown as reference
    from discord_text import escape_markdown
    import random
    cases = ["**a** _b_ ~c~ ||d||", "> quote", ">>> block", "[a](b)", "### header",
             "https://x.test/a_b?q=a* <steam://a_b>.", "  - item", "a\\b", "日本語", ""]
    rng = random.Random(42)
    for _ in range(500):
        text = "\n".join(rng.choices(cases, k=4))
        assert escape_markdown(text) == reference(text)
