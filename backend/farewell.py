"""Leave message for Telegram groups (official + custom bots): a short note when a member
leaves on their own. Removals by admins or the bot get no note.

Off by default (settings["leave"]). The note can delete itself after a while, so a busy group
isn't filled with goodbyes. Kill switch: LEAVE_MESSAGES_ENABLED=0.
"""
import logging
import os

log = logging.getLogger(__name__)

KEY = "leave"
MESSAGE_MAX = 300
DEFAULT_MESSAGE = "👋 {name} left the group."
DELETE_AFTER = (0, 60, 300, 3600)        # seconds; 0 = keep


class LeaveError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def enabled() -> bool:
    return os.environ.get("LEAVE_MESSAGES_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def config(section) -> dict:
    raw = section if isinstance(section, dict) else {}
    try:
        after = int(raw.get("delete_after", 300))
    except (TypeError, ValueError):
        after = 300
    return {"enabled": bool(raw.get("enabled")), "message": str(raw.get("message") or "").strip()[:MESSAGE_MAX],
            "delete_after": after if after in DELETE_AFTER else 300}


def render(cfg, user) -> str:
    """Plain text: names are never parsed as formatting."""
    name = user.first_name or (f"@{user.username}" if user.username else "A member")
    return (cfg["message"] or DEFAULT_MESSAGE).replace("{name}", name)


def note_for(settings, message):
    """(text, delete_after) when this service message is someone leaving on their own, else None."""
    if not enabled():
        return None
    cfg = config((settings or {}).get(KEY))
    left = getattr(message, "left_chat_member", None)
    if not cfg["enabled"] or not left or left.is_bot:
        return None
    by = getattr(message, "from_user", None)
    if by is None or by.id != left.id:          # removed by someone else
        return None
    return render(cfg, left), cfg["delete_after"]


async def send(bot, chat_id, thread_id, note):
    """Post the note and schedule its removal. Never raises."""
    import asyncio
    text, after = note
    try:
        sent = await bot.send_message(chat_id=chat_id, text=text, message_thread_id=thread_id)
    except Exception as exc:  # noqa: BLE001
        log.info("[farewell] note not sent in %s: %s", chat_id, exc)
        return
    if after:
        async def drop():
            await asyncio.sleep(after)
            try:
                await bot.delete_message(chat_id=chat_id, message_id=sent.message_id)
            except Exception:  # noqa: BLE001 - already gone
                pass
        asyncio.get_running_loop().create_task(drop())


def save_settings(ref, body) -> dict:
    try:
        after = int(body.get("delete_after", 300))
    except (TypeError, ValueError):
        after = -1
    if after not in DELETE_AFTER:
        raise LeaveError("Choose when the note goes away.")
    cfg = config(body)
    ref.save_section(KEY, cfg)
    return cfg


def overview(ref) -> dict:
    return {"settings": config(ref.section(KEY)), "kill_switch": not enabled(), "default_message": DEFAULT_MESSAGE}
