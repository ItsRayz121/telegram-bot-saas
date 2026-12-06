"""Deliver /report notifications to group admins by private DM.

Shared by the official bot and custom bots so both honour the same settings:

    reports.notify_admins       "all" (every human admin) | "selected"
    reports.selected_admin_ids  Telegram user ids (a stray "@username" is matched
                                against the admin list, since a bot cannot DM a
                                username directly)

Telegram only lets a bot DM someone who has started it, so admins who have not
are skipped. Returns how many DMs were delivered.
"""
import logging
import os
import time

_log = logging.getLogger(__name__)

# Kill switch: REPORT_ADMIN_DMS=off stops the DMs. The group notice and the
# dashboard report still happen. Read on every call.


# One DM batch per reporter per chat per minute, so a member cannot flood every
# admin's inbox (and push the shared official bot into Telegram's flood limits)
# by repeating /report. The report itself is still recorded each time.
_COOLDOWN_SECONDS = 60
_last_batch: dict = {}  # (chat_id, reporter_id) -> time of the last DM batch


def _cooling_down(chat_id, reporter_id) -> bool:
    if reporter_id is None:
        return False
    now = time.time()
    if len(_last_batch) > 5000:  # keep memory bounded
        for k, t in list(_last_batch.items()):
            if now - t >= _COOLDOWN_SECONDS:
                del _last_batch[k]
    key = (str(chat_id), str(reporter_id))
    if now - _last_batch.get(key, 0) < _COOLDOWN_SECONDS:
        return True
    _last_batch[key] = now
    return False


def _enabled() -> bool:
    return os.getenv("REPORT_ADMIN_DMS", "on").strip().lower() not in ("off", "0", "false", "no")


async def _recipient_ids(bot, chat_id, rep_settings) -> list:
    mode = (rep_settings or {}).get("notify_admins", "all")
    admins = []
    try:
        admins = [a.user for a in await bot.get_chat_administrators(chat_id) if not a.user.is_bot]
    except Exception as exc:
        _log.debug("report_notify: get_chat_administrators failed for %s: %s", chat_id, exc)

    if mode == "selected":
        by_username = {(u.username or "").lower(): u.id for u in admins if u.username}
        ids = []
        for raw in (rep_settings or {}).get("selected_admin_ids") or []:
            s = str(raw).strip()
            if s.lstrip("-").isdigit():
                ids.append(int(s))
            elif s.lstrip("@").lower() in by_username:
                ids.append(by_username[s.lstrip("@").lower()])
        return list(dict.fromkeys(ids))
    return [u.id for u in admins]


async def dm_report_admins(bot, chat_id, rep_settings, text, *, parse_mode=None, reply_markup=None,
                           exclude_ids=(), reporter_id=None) -> int:
    if not _enabled() or _cooling_down(chat_id, reporter_id):
        return 0
    sent = 0
    skip = {int(x) for x in exclude_ids if str(x).lstrip("-").isdigit()}
    for uid in await _recipient_ids(bot, chat_id, rep_settings):
        if uid in skip:
            continue
        try:
            await bot.send_message(chat_id=uid, text=text, parse_mode=parse_mode,
                                   reply_markup=reply_markup, disable_web_page_preview=True)
            sent += 1
        except Exception as exc:  # not started the bot, blocked it, etc.
            _log.debug("report_notify: DM to %s failed: %s", uid, exc)
    return sent
