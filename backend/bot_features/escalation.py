"""
Global escalation service.

Any AI or Automation subsystem calls `trigger_escalation()` when it cannot
confidently handle a situation.  Admin DM replies are processed by
`handle_admin_reply()` which optionally feeds the answer back into the KB.

Issue types
-----------
  ai_kb       — KB auto-reply confidence below threshold
  ai_image    — image AI confidence below threshold
  automation  — scheduled post / poll / command execution failure
  command     — unknown/unrecognised bot command
  moderation  — moderation system uncertainty

Admin DM format
---------------
  [header message with metadata]
  [forwarded original message OR quoted text]

  The header message_id is stored in EscalationEvent.admin_dm_refs so that
  when an admin replies-to that header, we can match it back to the event.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

# ── Helpers ───────────────────────────────────────────────────────────────────

_ISSUE_LABELS = {
    "ai_kb":      "🤖 AI Knowledge Base",
    "ai_image":   "🖼️ AI Image Review",
    "automation": "⚙️ Automation",
    "command":    "📌 Bot Command",
    "moderation": "🛡️ Moderation",
}

_ISSUE_EMOJI = {
    "ai_kb":      "🤖",
    "ai_image":   "🖼️",
    "automation": "⚙️",
    "command":    "📌",
    "moderation": "🛡️",
}

# Prefix embedded in the header DM so we can distinguish escalation replies
_ESCALATION_MARKER = "⚠️ *Escalation #"


def _get_escalation_settings(group_settings: dict) -> dict:
    """Return merged escalation config.  Global key wins; falls back to image_ai legacy."""
    esc = group_settings.get("escalation", {})
    if not esc.get("enabled") and not esc.get("admin_ids"):
        # backward-compat: inherit from image_ai if global not yet configured
        img = group_settings.get("image_ai", {})
        if img.get("escalation_enabled") and img.get("escalation_admin_ids"):
            return {
                "enabled": True,
                "admin_ids": img["escalation_admin_ids"],
                "types": ["ai_kb", "ai_image", "automation", "command"],
                "auto_learn": True,
            }
    return esc


# ── Core trigger ──────────────────────────────────────────────────────────────

async def trigger_escalation(
    bot,                          # telegram.Bot instance
    group_settings: dict,         # group.settings dict
    issue_type: str,              # see _ISSUE_LABELS keys
    original_content: str,        # question / command / caption
    context_data: dict,           # {confidence, group_name, user_id, username, thread_id, ...}
    app,                          # Flask app for DB context
    group_id: int | None = None,
    telegram_group_id: str | None = None,
    bot_id: int | None = None,
    original_message=None,        # telegram.Message to forward (optional)
) -> int | None:
    """
    Record the escalation, notify the group owner in the dashboard inbox
    (bell/web-push), and DM the configured admins on Telegram.

    The dashboard notification and the EscalationEvent row happen for every
    escalation of an active type — even when Telegram-DM escalation is not
    configured — so an unanswered question always reaches a human somewhere.
    Telegram DMs additionally require escalation.enabled + admin_ids.

    Returns the EscalationEvent.id, or None if the type is disabled.
    """
    esc = _get_escalation_settings(group_settings)

    active_types = esc.get("types", ["ai_kb", "ai_image", "automation", "command"])
    if issue_type not in active_types:
        return None

    admin_ids = esc.get("admin_ids", []) if esc.get("enabled", False) else []

    group_name = context_data.get("group_name", "Unknown group")
    user_id    = context_data.get("user_id", "")
    username   = context_data.get("username", "")
    confidence = context_data.get("confidence")
    thread_id  = context_data.get("thread_id")

    user_str = f"@{username}" if username else (str(user_id) if user_id else "Unknown")
    label    = _ISSUE_LABELS.get(issue_type, issue_type.replace("_", " ").title())

    # Remember which group message asked, so an admin replying to it in the
    # group (or the dashboard answer) can be tied back to this escalation.
    if original_message is not None and getattr(original_message, "message_id", None):
        context_data = {**(context_data or {}), "message_id": original_message.message_id}

    # Record in DB first so we have an event id
    event_id = None
    with app.app_context():
        try:
            from ..models import db, EscalationEvent
            ev = EscalationEvent(
                group_id=group_id,
                telegram_group_id=str(telegram_group_id) if telegram_group_id else None,
                bot_id=bot_id,
                issue_type=issue_type,
                user_telegram_id=str(user_id) if user_id else None,
                user_username=username or None,
                original_content=original_content[:4000] if original_content else None,
                context_data=context_data,
                status="pending",
                admin_dm_refs=[],
            )
            db.session.add(ev)
            db.session.commit()
            event_id = ev.id
        except Exception as exc:
            logger.error("escalation: DB write failed: %s", exc)

    if event_id is None:
        return None

    # Dashboard inbox: notify the group owner in-app (bell + web push). This is
    # the guaranteed channel — it needs no Telegram DM permission and works even
    # when no escalation admins are configured.
    preview_short = (original_content or "")[:200]
    with app.app_context():
        try:
            from ..routes.notifications import create_notification
            from ..dashboard_links import official_group, custom_group
            owner_user_id = None
            link = None
            if telegram_group_id:
                from ..models import TelegramGroup
                _tg = TelegramGroup.query.filter_by(
                    telegram_group_id=str(telegram_group_id)
                ).first()
                if _tg:
                    owner_user_id = _tg.owner_user_id
                    link = official_group(telegram_group_id, ("ai", "Escalation"))
            elif group_id:
                from ..models import Group, Bot
                _grp = Group.query.get(group_id)
                if _grp:
                    _bot = Bot.query.get(_grp.bot_id)
                    if _bot:
                        owner_user_id = _bot.user_id
                        link = custom_group(_grp.bot_id, _grp.id, ("ai", "Escalation"))
            if owner_user_id:
                create_notification(
                    owner_user_id,
                    "ai_escalation",
                    f"AI needs a human answer in {group_name}",
                    f"{user_str} asked: “{preview_short}” — the AI had no answer. "
                    f"Reply via the escalation DM or add the answer to the knowledge base.",
                    metadata={"escalation_id": event_id, "group": group_name,
                              "issue_type": issue_type, "url": link,
                              "group_id": str(telegram_group_id or group_id or "")},
                )
        except Exception as exc:
            logger.warning("escalation: dashboard notification failed: %s", exc)

    # Build header message
    conf_str = f"{int(confidence * 100)}%" if confidence is not None else "N/A"
    preview  = (original_content or "")[:300]
    if len(original_content or "") > 300:
        preview += "…"

    header = (
        f"{_ESCALATION_MARKER}{event_id}* — {label}\n\n"
        f"👤 *User:* {user_str}\n"
        f"📍 *Group:* {group_name}\n"
        f"🏷️ *Issue:* {label}\n"
    )
    if confidence is not None:
        header += f"🎯 *Confidence:* {conf_str}\n"
    if thread_id:
        header += f"📂 *Thread ID:* {thread_id}\n"
    header += f"\n💬 *Content:*\n`{preview}`\n\n"
    header += "↩️ _Reply to this message with an answer to resolve & auto-learn._"

    dm_refs = []
    for admin_id in admin_ids:
        try:
            sent = await bot.send_message(
                chat_id=int(admin_id),
                text=header,
                parse_mode="Markdown",
            )
            dm_refs.append({"admin_id": str(admin_id), "msg_id": sent.message_id})

            # Forward original Telegram message if available
            if original_message:
                try:
                    await bot.forward_message(
                        chat_id=int(admin_id),
                        from_chat_id=original_message.chat_id,
                        message_id=original_message.message_id,
                    )
                except Exception:
                    pass
        except Exception as exc:
            # Most common cause: the admin has never opened a DM with the bot,
            # so Telegram forbids the send. The dashboard notification above
            # still delivered; surface this so it's diagnosable.
            logger.warning(
                "escalation: DM to admin %s failed (have they started the bot?): %s",
                admin_id, exc,
            )

    # Persist DM refs for reply matching
    with app.app_context():
        try:
            from ..models import db, EscalationEvent
            ev = EscalationEvent.query.get(event_id)
            if ev:
                ev.admin_dm_refs = dm_refs
                db.session.commit()
        except Exception as exc:
            logger.warning("escalation: failed to save dm_refs: %s", exc)

    logger.info("escalation: event #%s type=%s group=%s admins=%s",
                event_id, issue_type, telegram_group_id, len(dm_refs))
    return event_id


# ── Admin reply handler ───────────────────────────────────────────────────────

def handle_admin_reply(
    reply_text: str,
    admin_telegram_id: str,
    replied_to_message_id: int,
    app,
    bot_id: int | None = None,
) -> bool:
    """
    Call this when an admin sends a DM reply to the bot.  Detects whether the
    reply targets an escalation header, resolves the event, and optionally
    feeds the answer into the KB.

    Returns True if the reply was linked to an escalation event.
    """
    with app.app_context():
        try:
            from ..models import EscalationEvent

            # Find event where admin_dm_refs contains the replied-to message id
            events = EscalationEvent.query.filter_by(status="pending").all()
            target_event = None
            for ev in events:
                refs = ev.admin_dm_refs or []
                for ref in refs:
                    if (str(ref.get("admin_id")) == str(admin_telegram_id)
                            and ref.get("msg_id") == replied_to_message_id):
                        target_event = ev
                        break
                if target_event:
                    break

            if not target_event:
                return False

            resolve_event(target_event, reply_text, admin_telegram_id, source="telegram_dm")
            return True

        except Exception as exc:
            logger.error("escalation: handle_admin_reply failed: %s", exc)
            return False


def _settings_for_event(event) -> dict:
    """The owning group's settings (custom Group or official TelegramGroup)."""
    try:
        if event.group_id:
            from ..models import Group
            grp = Group.query.get(event.group_id)
            return (grp.settings or {}) if grp else {}
        if event.telegram_group_id:
            from ..models import TelegramGroup
            tg = TelegramGroup.query.filter_by(telegram_group_id=str(event.telegram_group_id)).first()
            return (tg.settings or {}) if tg else {}
    except Exception:
        pass
    return {}


def auto_learn_enabled(event) -> bool:
    return bool(_get_escalation_settings(_settings_for_event(event)).get("auto_learn", True))


def resolve_event(event, answer: str, admin_ref, source: str, learn: bool | None = None) -> bool:
    """Mark an escalation answered and, when auto-learn allows it, teach the bot.

    One path for every way an admin can answer: a reply to the escalation DM,
    a reply to the question in the group, or the dashboard. Must run inside an
    app context. `learn=None` follows the group's auto-learn setting; True /
    False overrides it (the dashboard's checkbox). Returns True if learned.
    """
    from ..models import db
    answer = (answer or "").strip()[:4000]
    event.status = "resolved"
    event.admin_answer = answer or event.admin_answer
    if admin_ref is not None:
        event.resolved_admin_telegram_id = str(admin_ref)[:100]
    event.resolved_at = event.resolved_at or datetime.utcnow()
    ctx = dict(event.context_data or {})
    ctx["answered_via"] = source
    event.context_data = ctx
    db.session.commit()
    logger.info("escalation: event #%s resolved via %s", event.id, source)
    should_learn = auto_learn_enabled(event) if learn is None else bool(learn)
    if should_learn and not event.learned and event.original_content and answer:
        _auto_learn(event, answer, None)
        return bool(event.learned)
    return False


def group_reply_learning_enabled() -> bool:
    """Kill switch: ESCALATION_GROUP_REPLY_LEARN=0 stops matching in-group admin replies."""
    import os
    return os.environ.get("ESCALATION_GROUP_REPLY_LEARN", "1").strip().lower() not in ("0", "false", "off", "no")


def match_group_reply(telegram_group_id=None, group_id=None, replied_to_message_id=None):
    """The pending escalation whose question (or the bot's ack of it) is the
    message an admin just replied to in the group, or None. DB only, no API
    calls, so the caller can check admin rights only when there is a match.
    Must run inside an app context.
    """
    if not replied_to_message_id or not group_reply_learning_enabled():
        return None
    from ..models import EscalationEvent
    q = EscalationEvent.query.filter_by(status="pending")
    if group_id:
        q = q.filter_by(group_id=group_id)
    elif telegram_group_id:
        q = q.filter_by(telegram_group_id=str(telegram_group_id), bot_id=None)
    else:
        return None
    for ev in q.order_by(EscalationEvent.created_at.desc()).limit(50).all():
        ctx = ev.context_data or {}
        ids = {ctx.get("message_id"), ctx.get("ack_message_id")}
        if replied_to_message_id in ids:
            return ev
    return None


def remember_ack(app, event_id, ack_message_id) -> None:
    """Store the bot's "I've passed this to the admins" reply id on the event,
    so an admin replying to that message is matched too. Best-effort."""
    if not event_id or not ack_message_id:
        return
    try:
        with app.app_context():
            from ..models import db, EscalationEvent
            ev = EscalationEvent.query.get(event_id)
            if ev:
                ev.context_data = {**(ev.context_data or {}), "ack_message_id": ack_message_id}
                db.session.commit()
    except Exception as exc:
        logger.debug("escalation: remember_ack failed: %s", exc)


def _auto_learn(event, answer: str, app) -> None:
    """Save the resolved escalation Q&A as an AI-knowledge auto-reply.

    Stored as an AutoResponse with use_as_ai_knowledge=True (trigger=question,
    response=admin answer) so the very next matching question is answered
    automatically. Works for both lineages: custom via group_id, official via
    telegram_group_id. (The previous KnowledgeDocument-based version referenced
    columns that don't exist, so it always failed silently.)
    """
    try:
        from ..models import db, AutoResponse

        question = (event.original_content or "").strip()
        if not question or not answer:
            return

        ar = AutoResponse(
            group_id=event.group_id,
            telegram_group_id=str(event.telegram_group_id) if event.telegram_group_id else None,
            trigger_text=question[:500],
            response_text=answer,
            match_type="contains",
            use_as_ai_knowledge=True,
            is_enabled=True,
        )
        db.session.add(ar)

        # Mark event as learned (column is best-effort; guard if absent).
        try:
            event.learned = True
        except Exception:
            pass
        db.session.commit()
        logger.info("escalation: auto-learned event #%s into KB auto-replies", event.id)
    except Exception as exc:
        logger.warning("escalation: auto_learn failed: %s", exc)


def post_answer_to_group(event, answer: str) -> bool:
    """Post an admin's dashboard answer in the group, as a reply to the question.

    Sent by whichever bot manages the group (official or the owner's custom
    bot). Falls back to a plain message when the question was deleted. Must run
    inside an app context. Returns True when Telegram accepted it. Never raises.
    """
    try:
        import requests as _http
        from ..group_invite_flow import bot_for_chat
        from ..models import TelegramGroup, Group, Bot
        chat_id, owner_id = None, None
        if event.group_id:
            grp = Group.query.get(event.group_id)
            bot = Bot.query.get(grp.bot_id) if grp else None
            if grp and bot:
                chat_id, owner_id = grp.telegram_group_id, bot.user_id
        elif event.telegram_group_id:
            tg = TelegramGroup.query.filter_by(telegram_group_id=str(event.telegram_group_id)).first()
            if tg:
                chat_id, owner_id = tg.telegram_group_id, tg.owner_user_id
        if not chat_id or not owner_id or not (answer or "").strip():
            return False
        sender = bot_for_chat(chat_id, owner_id)
        if not sender or not sender.token:
            return False
        ctx = event.context_data or {}
        who = f"@{event.user_username}" if event.user_username else None
        text = (f"{who} " if who else "") + "Answer from the admins:\n\n" + answer.strip()[:3500]
        payload = {"chat_id": chat_id, "text": text}
        if ctx.get("thread_id"):
            payload["message_thread_id"] = ctx["thread_id"]
        if ctx.get("message_id"):
            payload["reply_parameters"] = {"message_id": ctx["message_id"], "allow_sending_without_reply": True}
        r = _http.post(f"https://api.telegram.org/bot{sender.token}/sendMessage", json=payload, timeout=8)
        ok = r.ok and (r.json() or {}).get("ok")
        if not ok:
            logger.warning("escalation: posting answer for #%s failed: %s", event.id, r.text[:200])
        return bool(ok)
    except Exception as exc:
        logger.warning("escalation: post_answer_to_group failed: %s", exc)
        return False


async def maybe_learn_from_group_reply(message, app, is_admin, telegram_group_id=None, group_id=None) -> bool:
    """An admin replied in the group to an escalated question (or to the bot's
    "I've passed this on" message): resolve it and, when auto-learn is on, save
    the answer so the bot answers it itself next time.

    Cheap for ordinary messages: returns before any query unless the message is
    a text reply, and checks admin rights (`is_admin`, an async callable) only
    when the replied-to message belongs to a pending escalation. Never raises.
    Kill switch: ESCALATION_GROUP_REPLY_LEARN=0.
    """
    try:
        replied = getattr(message, "reply_to_message", None)
        text = (getattr(message, "text", None) or "").strip()
        sender = getattr(message, "from_user", None)
        if not replied or not text or text.startswith("/") or not app or not sender or sender.is_bot:
            return False
        if not group_reply_learning_enabled():
            return False
        with app.app_context():
            ev = match_group_reply(telegram_group_id=telegram_group_id, group_id=group_id,
                                   replied_to_message_id=replied.message_id)
            event_id = ev.id if ev else None
        if not event_id or not await is_admin():
            return False
        with app.app_context():
            from ..models import EscalationEvent
            ev = EscalationEvent.query.get(event_id)
            if not ev or ev.status != "pending":
                return False
            resolve_event(ev, text, sender.id, source="group_reply")
        return True
    except Exception as exc:
        logger.debug("escalation: group reply learning failed: %s", exc)
        return False
