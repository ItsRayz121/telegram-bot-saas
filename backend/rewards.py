"""Rewards shop: members spend the XP they earned on rewards the admins list.
Works for official and custom bots (group_ref). The Discord board has its own copy of the
same rules (discord-board/backend/rewards.py).

There is no second currency. A member's balance is their XP minus what they have spent in
this group (RewardWallet.spent), so spending never lowers their XP, level or rank.

Kinds on Telegram: custom (an admin hands it over), whitelist (the member's saved /wallet is
attached) and giveaway (an entry into a running giveaway). Telegram only lets admins carry a
custom title, so titles are not offered.

The shop is a message in the group with one button per reward. The first tap says what it
costs, a second tap within a minute buys it. Spending is one conditional update
(spent + cost <= XP), and stock is another, so two quick taps can't overspend or oversell.
A reward that needs approval holds the points until an admin approves it; a decline gives
them back.

Kill switch: REWARDS_ENABLED=0 stops buying (the dashboard still works).
"""
import asyncio
import csv
import html
import io
import logging
import os
import threading
import time
from datetime import datetime

from . import group_ref, retry_policy

log = logging.getLogger(__name__)

KINDS = ("custom", "whitelist", "giveaway")
PENDING, DONE, DECLINED = "pending", "done", "declined"
NAME_MAX, DETAILS_MAX = 80, 300
COST_MAX = 1_000_000
LIMITS = {"free": 3, "pro": 50, "enterprise": 100}      # listed rewards per group
CONFIRM_SECONDS = 60
_taps: dict = {}
_taps_lock = threading.Lock()


class RewardError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def enabled():
    return os.environ.get("REWARDS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def limit_for(ref):
    from .engagement import _is_paid
    from .models import db, User
    user = db.session.get(User, ref.owner_id) if ref.owner_id else None
    return LIMITS.get(user.subscription_tier, LIMITS["pro"]) if _is_paid(user) else LIMITS["free"]


def _scope(model, ref):
    return model.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)


def _rewards(ref):
    from .models import Reward
    return _scope(Reward, ref).filter_by(deleted=False)


# ── Points ───────────────────────────────────────────────────────────────────

def _member(ref, user_id):
    from .models import Member, OfficialMember
    if ref.bot_key == "official":
        return OfficialMember.query.filter_by(telegram_group_id=ref.chat_id, telegram_user_id=str(user_id)).first()
    return Member.query.filter_by(group_id=ref.row.id, telegram_user_id=str(user_id)).first()


def _wallet(ref, user_id, create=False):
    from sqlalchemy.exc import IntegrityError
    from .models import db, RewardWallet
    w = _scope(RewardWallet, ref).filter_by(user_id=user_id).first()
    if w is None and create:
        db.session.add(RewardWallet(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id, spent=0))
        try:
            db.session.commit()
        except IntegrityError:          # made at the same moment by another tap
            db.session.rollback()
        w = _scope(RewardWallet, ref).filter_by(user_id=user_id).first()
    return w


def balance(ref, user_id):
    """(points to spend, XP earned, spent)."""
    m = _member(ref, user_id)
    xp = (m.xp or 0) if m else 0
    w = _wallet(ref, user_id)
    spent = (w.spent or 0) if w else 0
    return max(0, xp - spent), xp, spent


# ── Dashboard: rewards ───────────────────────────────────────────────────────

def _number(value, lo, hi, what, optional=False):
    if optional and value in (None, ""):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = None
    if n is None or not lo <= n <= hi:
        raise RewardError(f"{what} must be between {lo} and {hi}.")
    return n


def _clean(ref, body, current=None):
    from .models import Giveaway
    get = (lambda k, d=None: body.get(k, getattr(current, k) if current else d))
    name = str(get("name") or "").strip()[:NAME_MAX]
    if not name:
        raise RewardError("Name the reward.")
    kind = get("kind", "custom")
    if kind not in KINDS:
        raise RewardError("Choose what kind of reward it is.")
    out = {"name": name, "details": str(get("details") or "").strip()[:DETAILS_MAX] or None, "kind": kind,
           "cost": _number(get("cost"), 1, COST_MAX, "The price"),
           "stock": _number(get("stock"), 0, 100_000, "Stock", optional=True),
           "per_member": _number(get("per_member"), 1, 1000, "The limit per member", optional=True),
           "needs_approval": bool(get("needs_approval", False)), "active": bool(get("active", True)),
           "giveaway_id": None}
    if kind == "giveaway":
        gid = get("giveaway_id")
        g = Giveaway.query.filter_by(id=gid, chat_id=ref.chat_id, bot_key=ref.bot_key).first() if str(gid or "").isdigit() else None
        if g is None or g.status != "active":
            raise RewardError("Choose a running giveaway.")
        out["giveaway_id"] = g.id
    return out


def get_reward(ref, reward_id):
    r = _rewards(ref).filter_by(id=reward_id).first()
    if r is None:
        raise RewardError("That reward doesn't exist.", 404, "not_found")
    return r


def create_reward(ref, body):
    from .models import db, Reward
    fields = _clean(ref, body)
    cap = limit_for(ref)
    if _rewards(ref).count() >= cap:
        raise RewardError(f"Your plan allows {cap} rewards per group. Delete one or upgrade.", 403, "PLAN_LIMIT_REACHED")
    r = Reward(chat_id=ref.chat_id, bot_key=ref.bot_key, position=_rewards(ref).count(), deleted=False, **fields)
    db.session.add(r)
    db.session.commit()
    refresh_shop(ref)
    return r


def update_reward(ref, r, body):
    from .models import db
    for k, v in _clean(ref, body, r).items():
        setattr(r, k, v)
    db.session.commit()
    refresh_shop(ref)
    return r


def delete_reward(ref, r):
    """Hidden, not removed: redemptions still point at it."""
    from .models import db
    r.deleted, r.active = True, False
    db.session.commit()
    refresh_shop(ref)


# ── Dashboard: redemptions ───────────────────────────────────────────────────

def get_redemption(ref, redemption_id):
    from .models import RewardRedemption
    x = _scope(RewardRedemption, ref).filter_by(id=redemption_id).first()
    if x is None:
        raise RewardError("That request doesn't exist.", 404, "not_found")
    return x


def _give_back(ref, x):
    """Return the points and the stock of a declined request. The caller commits."""
    from .models import Reward, RewardWallet
    RewardWallet.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=x.user_id).update(
        {"spent": RewardWallet.spent - x.cost}, synchronize_session=False)
    Reward.query.filter(Reward.id == x.reward_id, Reward.stock.isnot(None)).update(
        {"stock": Reward.stock + 1}, synchronize_session=False)


def decide(ref, x, approve, user_id):
    """Approve (and deliver) or decline a pending request. Returns a warning or None."""
    from .models import db, Reward, RewardRedemption
    new = DONE if approve else DECLINED
    if not RewardRedemption.query.filter_by(id=x.id, status=PENDING).update(
            {"status": new, "decided_by": user_id, "decided_at": datetime.utcnow()}, synchronize_session=False):
        db.session.rollback()
        raise RewardError("Someone already answered that request.", 409, "decided")
    warning = None
    if approve:
        r = db.session.get(Reward, x.reward_id)
        problem = _deliver(ref, r, x.user_id, x.name) if r else None
        if problem:                     # couldn't hand it over: decline and give the points back
            RewardRedemption.query.filter_by(id=x.id).update({"status": DECLINED}, synchronize_session=False)
            _give_back(ref, x)
            warning = f"{problem} The points were given back."
    else:
        _give_back(ref, x)
    ref.log("reward_" + ("approved" if approve and not warning else "declined"),
            f"Reward {x.reward_name} for {x.name}: {'approved' if approve and not warning else 'declined'}", x.user_id)
    db.session.commit()
    refresh_shop(ref)
    return warning


def overview(ref):
    from .models import Giveaway, RewardRedemption, RewardShop
    rows = (_scope(RewardRedemption, ref).order_by(RewardRedemption.status != PENDING, RewardRedemption.id.desc())
            .limit(200).all())
    shop = _scope(RewardShop, ref).first()
    running = _scope(Giveaway, ref).filter_by(status="active").order_by(Giveaway.ends_at).all()
    return {"rewards": [r.to_dict() for r in _rewards(ref).order_by("position", "id").all()],
            "redemptions": [x.to_dict() for x in rows],
            "pending": sum(1 for x in rows if x.status == PENDING),
            "shop": {"posted": bool(shop and shop.message_id), "topic_id": shop.topic_id if shop else None,
                     "posted_at": shop.posted_at.isoformat() + "Z" if shop and shop.posted_at else None},
            "giveaways": [{"id": g.id, "name": g.prize} for g in running],
            "kinds": list(KINDS), "limit": limit_for(ref), "kill_switch": not enabled()}


def export_csv(ref):
    from .models import RewardRedemption
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date (UTC)", "Member", "Telegram ID", "Reward", "Points", "Wallet", "Status"])
    for x in _scope(RewardRedemption, ref).order_by(RewardRedemption.id.desc()).limit(5000):
        w.writerow([f"{x.created_at:%Y-%m-%d %H:%M}", _cell(x.name), x.user_id, _cell(x.reward_name), x.cost,
                    _cell(x.wallet), x.status])
    return out.getvalue()


def _cell(value):
    """Text a spreadsheet won't run as a formula."""
    text = str(value or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


# ── The shop message ─────────────────────────────────────────────────────────

def _shown(ref):
    return _rewards(ref).filter_by(active=True).order_by("position", "id").limit(20).all()


def shop_text(ref, rewards):
    lines = ["🛍 <b>Rewards shop</b>", "Spend the XP you earned. Spending never lowers your level.", ""]
    if not rewards:
        lines.append("Nothing to buy right now.")
    for r in rewards:
        left = "" if r.stock is None else (" · sold out" if r.stock <= 0 else f" · {r.stock} left")
        lines.append(f"<b>{html.escape(r.name)}</b> — {r.cost:,} points{left}")
        if r.details:
            lines.append(html.escape(r.details))
    lines += ["", "Tap a reward to buy it."]
    return "\n".join(lines)


def _keyboard(rewards):
    rows = [[{"text": f"{r.name[:40]} · {r.cost:,}", "callback_data": f"rw:{r.id}"}] for r in rewards]
    rows.append([{"text": "My points", "callback_data": "rw:me"}])
    return {"inline_keyboard": rows}


def post_shop(ref, body):
    """Post the shop message (replacing the old one)."""
    from .models import db, RewardShop
    topic = body.get("topic_id")
    if topic not in (None, "") and not str(topic).lstrip("-").isdigit():
        raise RewardError("That topic isn't valid.")
    rewards = _shown(ref)
    if not rewards:
        raise RewardError("Add a reward first.", 409, "empty")
    shop = _scope(RewardShop, ref).first() or RewardShop(chat_id=ref.chat_id, bot_key=ref.bot_key)
    params = {"message_thread_id": int(topic)} if topic not in (None, "") else {}
    ok, res = group_ref.telegram_call(ref.token(), "sendMessage", chat_id=ref.chat_id, text=shop_text(ref, rewards),
                                      parse_mode="HTML", reply_markup=_keyboard(rewards), **params)
    if not ok:
        raise RewardError(retry_policy.friendly(res), 502, "telegram")
    if shop.message_id:
        group_ref.telegram_call(ref.token(), "deleteMessage", timeout=6, chat_id=ref.chat_id, message_id=shop.message_id)
    shop.topic_id = int(topic) if topic not in (None, "") else None
    shop.message_id, shop.posted_at = res.get("message_id"), datetime.utcnow()
    db.session.add(shop)
    db.session.commit()
    return shop


def refresh_shop(ref):
    """Bring the shop message up to date. Best effort: an admin may have deleted it."""
    from .models import RewardShop
    shop = _scope(RewardShop, ref).first()
    if not shop or not shop.message_id:
        return
    rewards = _shown(ref)
    ok, err = group_ref.telegram_call(ref.token(), "editMessageText", timeout=8, chat_id=ref.chat_id,
                                      message_id=shop.message_id, text=shop_text(ref, rewards), parse_mode="HTML",
                                      reply_markup=_keyboard(rewards))
    if not ok and "not modified" not in str(err).lower():
        log.info("[rewards] shop in %s not refreshed: %s", ref.chat_id, err)


# ── Buying ───────────────────────────────────────────────────────────────────

def _deliver(ref, r, user_id, name):
    """Hand over what can be handed over automatically. Returns a problem or None. The caller commits."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, Giveaway, GiveawayEntry
    if r.kind != "giveaway":
        return None
    g = db.session.get(Giveaway, r.giveaway_id) if r.giveaway_id else None
    if g is None or g.status != "active" or g.ends_at <= datetime.utcnow():
        return "That giveaway is over."
    if GiveawayEntry.query.filter_by(giveaway_id=g.id, user_id=user_id).first():
        return "They're already in that giveaway."
    try:
        with db.session.begin_nested():
            db.session.add(GiveawayEntry(giveaway_id=g.id, user_id=user_id, name=(name or "")[:120]))
    except IntegrityError:
        return "They're already in that giveaway."
    return None


def _first_tap(key):
    """True the first time; False (and forgotten) when the same tap comes again within a minute."""
    now = time.monotonic()
    with _taps_lock:
        for k in [k for k, t in _taps.items() if now - t > CONFIRM_SECONDS]:
            _taps.pop(k, None)
        if key in _taps:
            _taps.pop(key, None)
            return False
        _taps[key] = now
        return True


def buy(ref, reward_id, user_id, name, confirm=None):
    """The text for the member. `confirm` is None for a real tap (two taps buy); True buys at once (tests, Discord)."""
    from .models import db, Reward, RewardRedemption, RewardWallet
    if not enabled():
        return "The shop is closed right now. Try again later."
    r = _rewards(ref).filter_by(id=reward_id, active=True).first()
    if r is None:
        return "That reward isn't for sale any more."
    points, xp, spent = balance(ref, user_id)
    if r.stock is not None and r.stock <= 0:
        return f"{r.name} is sold out."
    if r.per_member:
        had = _scope(RewardRedemption, ref).filter(RewardRedemption.reward_id == r.id, RewardRedemption.user_id == user_id,
                                                  RewardRedemption.status != DECLINED).count()
        if had >= r.per_member:
            return f"You can buy {r.name} {r.per_member} time{'' if r.per_member == 1 else 's'} at most."
    if points < r.cost:
        return f"{r.name} costs {r.cost:,} points. You have {points:,}."
    wallet = None
    if r.kind == "whitelist":
        m = _member(ref, user_id)
        wallet = (m.wallet_address or "").strip() if m else ""
        if not wallet:
            return "Save your wallet first: send /wallet and your address in the group."
    if r.kind == "giveaway":
        from .models import Giveaway, GiveawayEntry
        g = db.session.get(Giveaway, r.giveaway_id) if r.giveaway_id else None
        if g is None or g.status != "active" or g.ends_at <= datetime.utcnow():
            return "That giveaway is over."
        if GiveawayEntry.query.filter_by(giveaway_id=r.giveaway_id, user_id=user_id).first():
            return "You're already in that giveaway."
    if confirm is None and _first_tap(f"{ref.bot_key}:{ref.chat_id}:{user_id}:{r.id}"):
        return (f"{r.name} costs {r.cost:,} points. You have {points:,}.\n"
                f"Tap it again within a minute to buy it.")
    w = _wallet(ref, user_id, create=True)
    if not RewardWallet.query.filter(RewardWallet.id == w.id, RewardWallet.spent + r.cost <= xp).update(
            {"spent": RewardWallet.spent + r.cost}, synchronize_session=False):
        db.session.rollback()
        return f"{r.name} costs {r.cost:,} points. You have {balance(ref, user_id)[0]:,}."
    # The wallet row is locked now, so a repeated tap waits here: count again.
    if r.per_member and _scope(RewardRedemption, ref).filter(
            RewardRedemption.reward_id == r.id, RewardRedemption.user_id == user_id,
            RewardRedemption.status != DECLINED).count() >= r.per_member:
        db.session.rollback()
        return f"You can buy {r.name} {r.per_member} time{'' if r.per_member == 1 else 's'} at most."
    if r.stock is not None and not Reward.query.filter(Reward.id == r.id, Reward.stock > 0).update(
            {"stock": Reward.stock - 1}, synchronize_session=False):
        db.session.rollback()
        return f"{r.name} just sold out."
    status = PENDING if r.needs_approval else DONE
    if status == DONE:
        problem = _deliver(ref, r, user_id, name)
        if problem:
            db.session.rollback()
            return problem.replace("They're", "You're")
    first_pending = status == PENDING and not _scope(RewardRedemption, ref).filter_by(status=PENDING).first()
    db.session.add(RewardRedemption(reward_id=r.id, chat_id=ref.chat_id, bot_key=ref.bot_key, user_id=user_id,
                                    name=(name or "")[:120], reward_name=r.name, cost=r.cost, wallet=wallet, status=status))
    ref.log("reward_bought", f"{name or 'A member'} bought {r.name} for {r.cost} points", user_id)
    db.session.commit()
    if first_pending:
        retry_policy.notify_owner(ref.owner_id, "reward", "A reward is waiting for approval",
                                  f"{name or 'A member'} bought {r.name} in {ref.title}. Approve it in Engagement → Rewards.",
                                  group_id=ref.chat_id, ref=f"reward-pending:{ref.bot_key}:{ref.chat_id}")
    if r.stock is not None:
        refresh_shop(ref)
    left = balance(ref, user_id)[0]
    if status == PENDING:
        return f"Done! {r.name} is waiting for an admin to approve it. You have {left:,} points left."
    return f"Done! You bought {r.name}. You have {left:,} points left."


def _press_ref(chat_id, bot_key, bot_id, message_id):
    """The group whose shop was tapped. An official-page group can be run by a linked custom bot:
    its shop is stored under "official", so a tap on that shop message belongs there."""
    from .models import RewardShop
    if bot_key != "official":
        off = group_ref.get(chat_id, "official")
        if (off and str(off.token() or "").split(":")[0] == str(bot_id)
                and RewardShop.query.filter_by(chat_id=str(chat_id), bot_key="official",
                                               message_id=message_id).first()):
            return off
    return group_ref.get(chat_id, bot_key)


def register(application, app, bot_key):
    """Add the shop buttons to a bot. Must be registered before its catch-all button handler."""
    from telegram.ext import CallbackQueryHandler

    async def press(update, context):
        query = update.callback_query
        user, chat = query.from_user, query.message.chat if query.message else None
        what = query.data[3:]

        def work():
            with app.app_context():
                ref = _press_ref(chat.id, bot_key, context.bot.id, query.message.message_id)
                if ref is None:
                    return "This shop isn't open any more."
                name = f"@{user.username}" if user.username else user.full_name
                if what == "me":
                    points, xp, spent = balance(ref, user.id)
                    return f"You have {points:,} points to spend.\nEarned: {xp:,} XP · Spent: {spent:,}"
                return buy(ref, int(what), user.id, name)
        reply = await asyncio.to_thread(work) if chat else "Open the shop in its group."
        await query.answer(reply[:200], show_alert=True)
    application.add_handler(CallbackQueryHandler(press, pattern=r"^rw:(\d+|me)$"))
