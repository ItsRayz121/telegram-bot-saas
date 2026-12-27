"""Real Telegram pictures on the dashboard: members, groups and custom bots.

Telegram hands out pictures only through a bot's token, so the browser can't load them
itself. The dashboard asks for a batch of keys, the server fetches each picture once,
shrinks it to a 96 px WebP (about 3 KB) and keeps it in memory for a day. Tokens and
Telegram file links never leave the server; nothing is stored in the database.

A request never waits long for Telegram: what isn't ready is returned as "pending" and
the page asks again. Fetching runs on a few background threads, and only one request at a time
waits for it, because the web service has only four request threads in total: ten people opening
a campaign together must not hold up everything else.

Keys ("scope" names the group for u: keys, and must be one the user can open):
    u:<user id>      a member or admin of the scope group     bot  the bot running that group
    g:<chat id>      a group on /groups          lg:<bot id>:<group id>  a custom bot's group
    b:<bot id>       a custom bot                cb:<custom bot id>      the same, newer table
    hb:<hub bot id>  an Echo bot                 hg:<hub group id>       a group in Echo

The scope "campaign:<id>" is for the page a participant opens (/task/<id>): u: keys only, see
campaign_scope().

Kill switch: TELEGRAM_PHOTOS=0 (letters are shown instead).
"""
import base64
import io
import logging
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait

log = logging.getLogger(__name__)

KEYS_MAX = 40
SIZE = 96
CACHE_MAX = 1000
TTL, TTL_NONE, TTL_ERROR = 86400, 6 * 3600, 300
WAIT_SECONDS = 1.5
DOWNLOAD_MAX = 2_000_000

_cache = OrderedDict()        # (token id, what) -> (expires, data uri | None, loaded without an error)
_running = {}                 # (token id, what) -> Future
_lock = threading.Lock()
_pool = None
_may_wait = threading.Semaphore(1)       # the others answer "pending" at once


def enabled() -> bool:
    return os.environ.get("TELEGRAM_PHOTOS", "1").strip().lower() not in ("0", "off", "false", "no")


# ── Telegram ─────────────────────────────────────────────────────────────────

def _call(token, method, **params):
    from .group_ref import telegram_call
    ok, res = telegram_call(token, method, timeout=5, **params)
    if not ok:
        # "Refused" means there is no picture for us; anything else is worth another try soon.
        if isinstance(res, str) and any(w in res.lower() for w in ("not found", "bad request", "forbidden", "invalid")):
            return None
        raise RuntimeError(f"{method} failed")
    return res


def _shrink(raw):
    from PIL import Image
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    side = min(im.size)
    left, top = (im.width - side) // 2, (im.height - side) // 2
    im = im.crop((left, top, left + side, top + side)).resize((SIZE, SIZE))
    out = io.BytesIO()
    im.save(out, "WEBP", quality=78)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode()


def _file(token, file_id):
    import requests
    info = _call(token, "getFile", file_id=file_id)
    if not info or not info.get("file_path"):
        return None
    try:
        r = requests.get(f"https://api.telegram.org/file/bot{token}/{info['file_path']}", timeout=6)
    except requests.RequestException as exc:   # its text holds the token
        raise RuntimeError(exc.__class__.__name__) from None
    if r.status_code != 200 or len(r.content) > DOWNLOAD_MAX:
        return None
    return _shrink(r.content)


def _profile(token, user_id):
    return _largest_needed(token, _call(token, "getUserProfilePhotos", user_id=user_id, limit=1))


def _largest_needed(token, res):
    sizes = (res or {}).get("photos") or []
    if not sizes or not sizes[0]:
        return None
    pick = next((p for p in sizes[0] if p.get("width", 0) >= SIZE), sizes[0][-1])
    return _file(token, pick["file_id"])


def _chat(token, chat_id):
    photo = (_call(token, "getChat", chat_id=chat_id) or {}).get("photo") or {}
    return _file(token, photo["small_file_id"]) if photo.get("small_file_id") else None


def _load(token, what):
    kind, _, rest = what.partition(":")
    if kind == "chat":
        return _chat(token, rest)
    if kind == "self":
        bot_id = token.split(":", 1)[0]
        return _profile(token, bot_id) or _chat(token, bot_id)
    if kind == "admin":                       # not in our member list: ask Telegram if they are in the group
        chat_id, user_id = rest.rsplit(":", 1)
        member = _call(token, "getChatMember", chat_id=chat_id, user_id=user_id)
        if not member or member.get("status") in ("left", "kicked"):
            return None
        return _profile(token, user_id)
    if kind == "user" and ":" in rest:
        chat_id, user_id = rest.rsplit(":", 1)
        res = _call(token, "getUserProfilePhotos", user_id=user_id, limit=1)
        if res is None:
            # Telegram refuses people the bot has not met lately. Looking them up in the
            # group introduces them; then the picture can be read.
            if not _call(token, "getChatMember", chat_id=chat_id, user_id=user_id):
                return None
            res = _call(token, "getUserProfilePhotos", user_id=user_id, limit=1)
        return _largest_needed(token, res)
    return _profile(token, rest)


def _job(slot, token, what):
    ttl = TTL_ERROR
    data, ok = None, False
    try:
        data = _load(token, what)
        ttl, ok = (TTL if data else TTL_NONE), True
    except Exception as exc:  # noqa: BLE001 - never log the text, it can hold the token
        log.debug("picture %s not loaded: %s", what, exc.__class__.__name__)
    with _lock:
        _cache[slot] = (time.monotonic() + ttl, data, ok)
        _cache.move_to_end(slot)
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)
        _running.pop(slot, None)


def fetch(jobs):
    """jobs: {key: (token, what)}. Returns ({key: data uri | None}, [pending keys], whether any
    picture failed to load, so the answer must not be kept)."""
    global _pool
    slots, futures = {}, []
    with _lock:
        now = time.monotonic()
        for key, (token, what) in jobs.items():
            slot = (token.split(":", 1)[0], what)
            slots[key] = slot
            hit = _cache.get(slot)
            if hit and hit[0] > now:
                continue
            _cache.pop(slot, None)
            if slot not in _running:
                if _pool is None:
                    _pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="tg-photo")
                _running[slot] = _pool.submit(_job, slot, token, what)
            futures.append(_running[slot])
    if futures and _may_wait.acquire(blocking=False):
        try:
            wait(futures, timeout=WAIT_SECONDS)
        finally:
            _may_wait.release()
    with _lock:
        hits = {k: _cache[s] for k, s in slots.items() if s in _cache}
    return ({k: h[1] for k, h in hits.items()}, [k for k in jobs if k not in hits],
            any(not h[2] for h in hits.values()))


# ── Who may see what ─────────────────────────────────────────────────────────

def scope_ref(user_id, scope):
    """GroupRef of "official:<chat id>" or "bot:<bot id>:<group id>" when the user can open it."""
    from . import group_ref
    kind, _, rest = (scope or "").partition(":")
    if kind == "official" and rest:
        return group_ref.from_request(user_id, chat_id=rest)
    if kind == "bot" and rest.count(":") == 1 and rest.replace(":", "").isdigit():
        bot_id, group_id = map(int, rest.split(":"))
        return group_ref.from_request(user_id, bot_id=bot_id, group_id=group_id)
    return None


def campaign_scope(user_id, scope, keys):
    """(GroupRef, allowed keys) for "campaign:<id>". Participants can't open the group's pages, so
    this gives them only what their campaign page lists: the viewer must have taken part, the
    leaderboard must be shown to members, and only people on that board have a picture."""
    from . import engagement, group_ref
    from .models import Bot, EngagementCampaign, EngagementSubmission as Sub, Group, User
    raw = (scope or "").partition(":")[2]
    ids = [k[2:] for k in keys if k.startswith("u:") and k[2:].isdigit()]
    camp = EngagementCampaign.query.get(int(raw)) if raw.isdigit() and len(raw) < 10 and ids else None
    viewer = User.query.get(user_id) if camp and camp.status not in ("draft", "archived") else None
    if not viewer or not viewer.telegram_user_id:
        return None, []
    took_part = Sub.query.filter_by(campaign_id=camp.id, telegram_user_id=str(viewer.telegram_user_id)).first()
    if not took_part or not engagement.leaderboard_visible(camp):
        return None, []
    if camp.telegram_group_id:
        ref = group_ref.get(camp.telegram_group_id, "official")
    else:
        group = Group.query.get(camp.group_id) if camp.group_id else None
        bot = Bot.query.get(group.bot_id) if group else None
        ref = group_ref.get(group.telegram_group_id, f"bot:{bot.id}") if bot else None
    board = {str(uid) for (uid,) in Sub.query.with_entities(Sub.telegram_user_id).filter(
        Sub.campaign_id == camp.id, Sub.status == "verified", Sub.telegram_user_id.in_(ids))}
    return ref, [f"u:{uid}" for uid in ids if uid in board]


def custom_bot_name(ref):
    """The name of the custom bot running this group; None for the official bot."""
    from .models import Bot, CustomBot
    if ref is None:
        return None
    if ref.bot_key != "official":
        bot = Bot.query.get(ref.row.bot_id)
    elif (ref.row.linked_via_bot_type or "official") == "custom" and ref.row.linked_bot_id:
        bot = CustomBot.query.get(ref.row.linked_bot_id)
    else:
        return None
    return (bot.bot_name or (bot.bot_username and f"@{bot.bot_username}")) if bot else None


def resolve(user_id, keys, scope=None, ref=None):
    """{key: (token, what)} for the keys this user may see; the rest are left out."""
    from . import group_ref
    from .models import Bot, CustomBot, Member, OfficialMember, TelegramGroup
    out, tokens = {}, {}

    def add(key, token_fn, cache_key, what):
        if cache_key not in tokens:
            try:
                tokens[cache_key] = token_fn()
            except Exception:  # noqa: BLE001 - an unreadable token only means no picture
                tokens[cache_key] = None
        if tokens[cache_key]:
            out[key] = (tokens[cache_key], what)

    def split(key, n):
        parts = key.split(":")
        return parts[1:] if len(parts) == n + 1 else None

    people = [k for k in keys if k.startswith("u:") and k[2:].isdigit()]
    if ref and "bot" in keys:
        add("bot", ref.token, scope, "self")
    if people and ref:
        ids = [k[2:] for k in people]
        model, flt = ((OfficialMember, OfficialMember.telegram_group_id == ref.chat_id)
                      if ref.bot_key == "official" else (Member, Member.group_id == ref.row.id))
        known = {str(r[0]) for r in model.query.with_entities(model.telegram_user_id)
                 .filter(flt, model.telegram_user_id.in_(ids))}
        for uid in ids:
            add(f"u:{uid}", ref.token, scope, f"user:{ref.chat_id}:{uid}" if uid in known else f"admin:{ref.chat_id}:{uid}")
    for key in keys:
        kind = key.split(":", 1)[0]
        if kind == "g" and (p := split(key, 1)):
            ref = group_ref.from_request(user_id, chat_id=p[0])
            if ref:
                add(key, ref.token, key, f"chat:{ref.chat_id}")
        elif kind == "lg" and (p := split(key, 2)) and p[0].isdigit() and p[1].isdigit():
            ref = group_ref.from_request(user_id, bot_id=int(p[0]), group_id=int(p[1]))
            if ref:
                add(key, ref.token, f"b:{p[0]}", f"chat:{ref.chat_id}")
        elif kind == "b" and (p := split(key, 1)) and p[0].isdigit():
            bot = Bot.query.filter_by(id=int(p[0]), user_id=user_id).first()
            if bot:
                add(key, bot.get_token, key, "self")
        elif kind == "cb" and (p := split(key, 1)) and p[0].isdigit():
            cb = CustomBot.query.filter_by(id=int(p[0]), owner_user_id=user_id).first()
            if cb:
                add(key, cb.get_token, key, "self")
        elif kind in ("hb", "hg") and (p := split(key, 1)):
            job = _echo(user_id, kind, p[0])
            if job:
                add(key, *job)
    return out


def _echo(user_id, kind, ident):
    from .assistant.hub_models import HubBotIdentity, HubConnectedGroup
    from .config import Config
    from .models import CustomBot, TelegramGroup
    from . import group_ref

    def bot_token(bot):
        if bot.bot_type != "custom":
            return lambda: Config.ECHO_BOT_TOKEN
        if bot.custom_bot_id:
            cb = CustomBot.query.filter_by(id=bot.custom_bot_id, owner_user_id=user_id).first()
            return cb.get_token if cb else (lambda: None)
        from .utils.encryption import decrypt_value
        return lambda: decrypt_value(bot.telegram_bot_token)

    if kind == "hb":
        bot = HubBotIdentity.query.filter_by(id=ident, user_id=user_id).first()
        return (bot_token(bot), f"hb:{ident}", "self") if bot and bot.bot_type == "custom" else None
    g = HubConnectedGroup.query.filter_by(id=ident, user_id=user_id).first()
    bot = HubBotIdentity.query.get(g.bot_id) if g else None
    if not bot:
        return None
    what = f"chat:{g.telegram_group_id}"
    if bot.bot_type == "custom" or Config.ECHO_BOT_TOKEN:
        return bot_token(bot), f"hb:{bot.id}", what
    # Echo's own token lives on the worker only; use the group's Telegizer bot when it has one.
    tg = TelegramGroup.query.filter_by(telegram_group_id=str(g.telegram_group_id), owner_user_id=user_id).first()
    return (group_ref._official(tg).token, f"g:{g.telegram_group_id}", what) if tg else None
