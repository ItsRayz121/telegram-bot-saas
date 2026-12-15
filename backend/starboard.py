"""Starboard (Hall of Fame) for Telegram groups (official + custom bots).

When a message gets enough reactions, the bot forwards it to a Hall of Fame: a topic of the
group, or a channel where the bot is an admin. Forwarding keeps the author's name. The author
can get XP for it. Off by default (settings["starboard"]).

Telegram tells a bot who reacted (message_reaction updates) only when the bot is an admin of
the group, and never says who wrote the message, so the votes are kept here, one per person
and message, for VOTE_DAYS. A person reacting to their own message can't be told apart.

Kill switch: STARBOARD_ENABLED=0 (votes are not counted, nothing is forwarded).
"""
import logging
import os
import time
from datetime import datetime

from . import group_ref

log = logging.getLogger(__name__)

KEY = "starboard"
MAX_TRIES = 3                   # forwarding a message, then it is left alone
EMOJI_MAX = 8


class StarboardError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def enabled() -> bool:
    return os.environ.get("STARBOARD_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def _int(v, lo, hi, default):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return n if lo <= n <= hi else default


def config(section) -> dict:
    raw = section if isinstance(section, dict) else {}
    channel = str(raw.get("channel") or "").strip()[:64]
    return {"enabled": bool(raw.get("enabled")), "emoji": str(raw.get("emoji") or "").strip()[:EMOJI_MAX],
            "threshold": _int(raw.get("threshold"), 2, 100, 5), "topic_id": raw.get("topic_id") or None,
            "channel": channel, "xp": _int(raw.get("xp"), 0, 500, 20)}


def _channel_ok(value) -> bool:
    v = value.lstrip("@")
    return (value.startswith("@") and 5 <= len(v) <= 32 and v.replace("_", "").isalnum()) or value.lstrip("-").isdigit()


def _owner_runs(ref, channel):
    """The bot may be an admin of many channels, some of them other customers'. Posting is
    only allowed into one the group's owner runs, checked with their linked Telegram account."""
    from .models import User, db
    owner = db.session.get(User, ref.owner_id) if ref.owner_id else None
    tg_id = getattr(owner, "telegram_user_id", None)
    if not tg_id or not str(tg_id).lstrip("-").isdigit():
        raise StarboardError("Connect your Telegram account in Settings first, so we can check you run that channel.")
    ok, res = group_ref.telegram_call(ref.token(), "getChatMember", chat_id=channel, user_id=int(tg_id), timeout=8)
    if not ok or (res or {}).get("status") not in ("creator", "administrator"):
        raise StarboardError("You need to be an admin of that channel.")


def save_settings(ref, body) -> dict:
    for key, lo, hi, what in (("threshold", 2, 100, "Reactions needed"), ("xp", 0, 500, "XP for the author")):
        if body.get(key) not in (None, "") and _int(body.get(key), lo, hi, None) is None:
            raise StarboardError(f"{what} must be between {lo} and {hi}.")
    topic = body.get("topic_id")
    if topic not in (None, "") and not str(topic).lstrip("-").isdigit():
        raise StarboardError("That topic isn't valid.")
    channel = str(body.get("channel") or "").strip()
    if channel:
        if not _channel_ok(channel):
            raise StarboardError("Write the channel as @name or its numeric id.")
        ok, res = group_ref.telegram_call(ref.token(), "getChat", chat_id=channel, timeout=8)
        if not ok:
            raise StarboardError("The bot can't see that channel. Add it to the channel as an admin first.")
        channel = str(res.get("id") or channel)
        if channel != str(ref.chat_id):
            _owner_runs(ref, channel)
    cfg = config({**body, "channel": channel})
    ref.save_section(KEY, cfg)
    return cfg


def _emojis(reactions) -> set:
    out = set()
    for r in reactions or ():
        e = getattr(r, "emoji", None) or (r.get("emoji") if isinstance(r, dict) else None)
        out.add(e or "custom")
    return out


def counts_for(cfg, old, new) -> int:
    """+1 when this person's reaction now counts, -1 when it stopped counting, else 0."""
    want = cfg["emoji"]
    before, after = _emojis(old), _emojis(new)
    had = (want in before) if want else bool(before)
    has = (want in after) if want else bool(after)
    return (1 if has else -1) if has != had else 0


def vote(ref, message_id, user_id, delta) -> int:
    """Record the vote and return how many people count for the message now. Commits."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, StarVote
    q = StarVote.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key, message_id=message_id)
    if delta > 0:
        db.session.add(StarVote(chat_id=ref.chat_id, bot_key=ref.bot_key, message_id=message_id, user_id=user_id))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
    elif delta < 0:
        q.filter_by(user_id=user_id).delete(synchronize_session=False)
        db.session.commit()
    return q.count()


def claim(ref, message_id):
    """The StarPost row to forward now, or None when it was posted or gave up. Commits."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, StarPost
    post = StarPost.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key, message_id=message_id).first()
    if post is None:
        post = StarPost(chat_id=ref.chat_id, bot_key=ref.bot_key, message_id=message_id, attempts=0)
        db.session.add(post)
        try:
            db.session.commit()
        except IntegrityError:      # another reaction claimed it at the same moment
            db.session.rollback()
            return None
    if post.posted_message_id or post.attempts >= MAX_TRIES:
        return None
    # Conditional: one forward at a time, even when reactions arrive together.
    n = (StarPost.query.filter_by(id=post.id, attempts=post.attempts)
         .update({"attempts": post.attempts + 1}, synchronize_session=False))
    db.session.commit()
    return post if n else None


def forward(ref, cfg, post, count):
    """Forward the message to the Hall of Fame and pay the author. Commits. Returns True when posted."""
    from .models import db
    target = cfg["channel"] or ref.chat_id
    params = {"message_thread_id": int(cfg["topic_id"])} if cfg["topic_id"] and not cfg["channel"] else {}
    ok, res = group_ref.telegram_call(ref.token(), "forwardMessage", chat_id=target, from_chat_id=ref.chat_id,
                                      message_id=post.message_id, **params)
    if not ok:
        log.info("[starboard] %s/%s not forwarded (try %s): %s", ref.chat_id, post.message_id, post.attempts, res)
        if post.attempts >= MAX_TRIES:
            ref.log("starboard_failed", f"A message with {count} reactions couldn't go to the Hall of Fame: {res}")
            db.session.commit()
        return False
    post.posted_message_id, post.count, post.posted_at = res.get("message_id"), count, datetime.utcnow()
    origin = res.get("forward_origin") or {}
    author = origin.get("sender_user") or {}
    post.author_id = author.get("id")
    post.author_name = (author.get("first_name") or author.get("username") or origin.get("sender_user_name") or "")[:120]
    db.session.commit()
    if cfg["xp"] and author.get("id") and not author.get("is_bot"):
        from . import member_xp
        member_xp.grant(ref, author["id"], post.author_name, cfg["xp"], "starboard")
    return True


def overview(ref) -> dict:
    from .models import StarPost
    posts = (StarPost.query.filter(StarPost.chat_id == ref.chat_id, StarPost.bot_key == ref.bot_key,
                                   StarPost.posted_message_id.isnot(None))
             .order_by(StarPost.posted_at.desc()).limit(20).all())
    short = ref.chat_id[4:] if ref.chat_id.startswith("-100") else None
    return {"settings": config(ref.section(KEY)), "kill_switch": not enabled(),
            "posts": [{"id": p.id, "count": p.count, "author": p.author_name or "", "posted_at": p.posted_at.isoformat() + "Z",
                       "link": f"https://t.me/c/{short}/{p.message_id}" if short else None} for p in posts]}


OFF_CACHE_SECONDS = 60         # turning the starboard on reaches the bot within a minute
_off: dict = {}                # (chat id, bot key) -> until when the starboard is known to be off


def register(application, app, bot_key):
    """Count reactions. Runs in its own handler group, so the reaction-XP handler still runs."""
    import asyncio
    from telegram.ext import MessageReactionHandler
    from .appeals import _ref

    async def on_reaction(update, context):
        r = update.message_reaction
        if not r or not r.user or r.user.is_bot or not enabled():
            return
        key = (r.chat.id, bot_key)
        hit = _off.get(key)
        if hit and hit > time.time():           # starboard off here: no thread, no query
            return

        def work():
            with app.app_context():
                ref = _ref(r.chat.id, bot_key, context.bot.id)
                cfg = config(ref.section(KEY)) if ref is not None else {"enabled": False}
                if not cfg["enabled"]:
                    if len(_off) > 50_000:
                        _off.clear()
                    _off[key] = time.time() + OFF_CACHE_SECONDS
                    return
                delta = counts_for(cfg, r.old_reaction, r.new_reaction)
                if not delta:
                    return
                count = vote(ref, r.message_id, r.user.id, delta)
                if count >= cfg["threshold"]:
                    post = claim(ref, r.message_id)
                    if post is not None:
                        forward(ref, cfg, post, count)
        try:
            await asyncio.to_thread(work)
        except Exception as exc:  # noqa: BLE001 - a reaction must never break the bot
            log.warning("[starboard] reaction in %s not counted: %s", r.chat.id, exc)

    application.add_handler(MessageReactionHandler(on_reaction), group=7)
