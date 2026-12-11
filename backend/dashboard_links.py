"""Dashboard paths for notification deep links (metadata.url).

A notification should open the exact tab and sub-tab where the admin acts on
it, not a generic page. Tab ids and sub-tab labels must match
frontend/src/config/featureRegistry.js (the page reads ?tab=<id>&sub=<label>;
the first sub-tab of a tab is the default and is left out of the URL).

Two group pages exist: official-bot groups at /groups/<telegram chat id>, and
groups run by a user's own bot at /bot/<bot id>/group/<Group row id>.
"""
from urllib.parse import quote

# (tab id, sub-tab label) for each place a notification can point to.
REPORTS = ("moderation", "Reports")
NIGHT_MODE = ("moderation", "Behavior")
DIGEST = ("analytics", "Digest")
WORKFLOWS = ("automation", "Workflows")
SCHEDULED = ("automation", "Scheduler")
POLLS = ("automation", "Polls")


def _query(where):
    if not where:
        return ""
    tab, sub = where
    return f"?tab={quote(tab)}&sub={quote(sub)}"


def official_group(chat_id, where=None) -> str:
    return f"/groups/{chat_id}{_query(where)}"


def custom_group(bot_id, group_row_id, where=None) -> str:
    return f"/bot/{bot_id}/group/{group_row_id}{_query(where)}"


def group_by_chat(chat_id, where=None, bot_id=None) -> str:
    """Best path for a chat: the custom-bot page when bot_id names the bot that
    runs it there, otherwise the official /groups page."""
    if bot_id is not None:
        try:
            from .models import Group
            row = Group.query.filter_by(telegram_group_id=str(chat_id), bot_id=int(bot_id)).first()
            if row is not None:
                return custom_group(row.bot_id, row.id, where)
        except Exception:  # noqa: BLE001
            pass
    return official_group(chat_id, where)
