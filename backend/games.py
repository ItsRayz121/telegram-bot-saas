"""Skill mini-games for Telegram groups (official + custom bots), next to quizzes: XP for skill,
never for luck. No bets, no stakes, nothing to lose.

  * Unscramble: the bot posts a scrambled word; the first member to write the word wins.
  * Guess the number: the bot picks 1-100; members write numbers (3 tries each); when time is
    up the closest guess wins (the earliest one on a tie). The bot doesn't answer each guess,
    so the chat stays readable.

Answers are read from group messages. The message path asks has_live() first, which is
answered from a short in-memory cache, so a group without a game pays nothing. Winning is a
conditional update (live -> won), so two right answers can't both win.

Kill switch: GAMES_ENABLED=0 (no new games; live ones close without XP at their end time).
"""
import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta

from . import group_ref, retry_policy

log = logging.getLogger(__name__)

KINDS = ("unscramble", "number")
LIVE, WON, ENDED, CANCELLED = "live", "won", "ended", "cancelled"
GUESSES_PER_MEMBER = 3
OPEN_MINUTES = (2, 5, 10, 15, 30, 60)
XP_MAX = 500
CUSTOM_WORDS_MAX = 200
WORDS = ("garden", "planet", "rocket", "bridge", "castle", "market", "silver", "winter", "summer", "forest",
         "island", "pirate", "dragon", "wallet", "crypto", "bitcoin", "network", "battery", "picture", "kitchen",
         "library", "monster", "captain", "freedom", "harvest", "journey", "lantern", "morning", "pyramid", "rainbow",
         "sunrise", "thunder", "volcano", "whisper", "airport", "balance", "compass", "diamond", "element", "fortune",
         "galaxy", "horizon", "jungle", "kingdom", "lighthouse", "mountain", "notebook", "orchestra", "penguin", "quantum",
         "satellite", "telescope", "umbrella", "vacation", "waterfall", "keyboard", "blockchain", "community", "treasure",
         "adventure", "champion", "dinosaur", "elephant", "festival", "giraffe", "hospital", "invention", "language")
LIVE_TTL = 5                    # seconds: a game started from the dashboard is seen within this
_live = {"at": 0.0, "boards": {}}     # every (chat_id, bot_key) with a live game -> round id, one query
_cache_lock = threading.Lock()
_WORD = re.compile(r"^[a-z]{3,20}$")


class GameError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def enabled() -> bool:
    return os.environ.get("GAMES_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def _scope(model, ref):
    return model.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)


def config(section) -> dict:
    raw = section if isinstance(section, dict) else {}
    words = [w.strip().lower() for w in (raw.get("words") or []) if isinstance(w, str) and _WORD.match(w.strip().lower())]
    return {"words": sorted(set(words))[:CUSTOM_WORDS_MAX], "only_mine": bool(raw.get("only_mine")) and bool(words)}


def save_words(ref, body) -> dict:
    raw = body.get("words") or []
    if isinstance(raw, str):
        raw = re.split(r"[\s,]+", raw)
    bad = [w for w in raw if w and not _WORD.match(str(w).strip().lower())]
    if bad:
        raise GameError(f"Words are 3 to 20 letters, a to z only: {', '.join(map(str, bad[:3]))}")
    cfg = config({"words": raw, "only_mine": body.get("only_mine")})
    if len([w for w in raw if w]) > CUSTOM_WORDS_MAX:
        raise GameError(f"Up to {CUSTOM_WORDS_MAX} words.")
    ref.save_section("games", cfg)
    return cfg


def scramble(word, rng=random) -> str:
    letters = list(word)
    for _ in range(10):
        rng.shuffle(letters)
        if "".join(letters) != word:
            break
    return "".join(letters).upper()


def _forget(ref=None):
    """Read the live set again on the next message (this process)."""
    with _cache_lock:
        _live["at"] = 0.0


def start(ref, kind, minutes, xp, topic_id=None, rng=random) -> dict:
    from .models import db, GameRound
    if kind not in KINDS:
        raise GameError("Choose a game.")
    if minutes not in OPEN_MINUTES:
        raise GameError("Choose how long the game stays open.")
    if not isinstance(xp, int) or not 0 <= xp <= XP_MAX:
        raise GameError(f"XP must be between 0 and {XP_MAX}.")
    if topic_id not in (None, "") and not str(topic_id).lstrip("-").isdigit():
        raise GameError("That topic isn't valid.")
    if not enabled():
        raise GameError("Mini-games are paused for maintenance.", 503, "kill_switch")
    if _scope(GameRound, ref).filter_by(status=LIVE).first():
        raise GameError("A game is already running here. Wait for it to end or stop it.", 409, "live")
    if kind == "unscramble":
        cfg = config(ref.section("games"))
        pool = cfg["words"] if cfg["only_mine"] else (list(WORDS) + cfg["words"])
        answer = rng.choice(pool)
        text = (f"🔤 Unscramble the word: <b>{scramble(answer, rng)}</b>\n"
                f"First right answer wins {xp} XP. {minutes} min.")
    else:
        answer = str(rng.randint(1, 100))
        text = (f"🔢 Guess the number from 1 to 100.\nWrite numbers here, {GUESSES_PER_MEMBER} tries each. "
                f"When time is up the closest guess wins {xp} XP. {minutes} min.")
    params = {"message_thread_id": int(topic_id)} if topic_id not in (None, "") else {}
    ok, res = group_ref.telegram_call(ref.token(), "sendMessage", chat_id=ref.chat_id, text=text, parse_mode="HTML", **params)
    if not ok:
        raise GameError(f"Telegram refused: {retry_policy.friendly(res)}", 502, "telegram")
    g = GameRound(chat_id=ref.chat_id, bot_key=ref.bot_key, kind=kind, answer=answer, xp=xp, status=LIVE,
                  topic_id=int(topic_id) if topic_id not in (None, "") else None, message_id=res.get("message_id"),
                  ends_at=datetime.utcnow() + timedelta(minutes=minutes))
    db.session.add(g)
    db.session.commit()
    _forget(ref)
    return g.to_dict()


def maybe_live(chat_id, bot_key) -> bool:
    """In-memory check for the message path, no app context needed: False means no game here for
    sure. True when the set is stale (answer() reads it again) or this group has a game."""
    with _cache_lock:
        return time.time() - _live["at"] >= LIVE_TTL or (str(chat_id), bot_key) in _live["boards"]


def has_live(chat_id, bot_key):
    """The live round id in this chat, or None. Needs an app context. One query for every group at
    most every LIVE_TTL seconds, and only while messages arrive."""
    now = time.time()
    with _cache_lock:
        if now - _live["at"] < LIVE_TTL:
            return _live["boards"].get((str(chat_id), bot_key))
    from .models import GameRound
    rows = (GameRound.query.with_entities(GameRound.chat_id, GameRound.bot_key, GameRound.id)
            .filter(GameRound.status == LIVE).limit(5000).all())
    with _cache_lock:
        _live["boards"], _live["at"] = {(str(c), k): r for c, k, r in rows}, now
        return _live["boards"].get((str(chat_id), bot_key))


def answer(chat_id, bot_key, user_id, name, text):
    """A group message while a game may be live. Returns text to post, or None. Needs an app context."""
    if not enabled() or not maybe_live(chat_id, bot_key):
        return None
    rid = has_live(chat_id, bot_key)
    if not rid:
        return None
    from .models import db, GameGuess, GameRound
    g = db.session.get(GameRound, rid)
    if g is None or g.status != LIVE or g.ends_at <= datetime.utcnow():
        return None
    guess = (text or "").strip().lower()
    if g.kind == "unscramble":
        if re.sub(r"[^a-z]", "", guess) != g.answer:
            return None
        won = (GameRound.query.filter_by(id=g.id, status=LIVE)
               .update({"status": WON, "winner_id": user_id, "winner_name": (name or "")[:120],
                        "ended_at": datetime.utcnow()}, synchronize_session=False))
        db.session.commit()
        if not won:
            return None
        _forget()
        _pay(g, user_id, name)
        return f"🎉 {name} got it: {g.answer.upper()}!" + (f" +{g.xp} XP" if g.xp else "")
    if not re.fullmatch(r"\d{1,3}", guess) or not 1 <= int(guess) <= 100:
        return None
    if GameGuess.query.filter_by(round_id=g.id, user_id=user_id).count() >= GUESSES_PER_MEMBER:
        return None
    db.session.add(GameGuess(round_id=g.id, user_id=user_id, name=(name or "")[:120], value=int(guess)))
    db.session.commit()
    return None


def _pay(g, user_id, name):
    if not g.xp:
        return
    ref = group_ref.get(g.chat_id, g.bot_key)
    if ref is not None:
        from . import member_xp
        member_xp.grant(ref, user_id, name, g.xp, f"game {g.kind}")


def close(g) -> str | None:
    """End a live round whose time is up. Returns the text to post. Commits."""
    from .models import db, GameGuess, GameRound
    winner = None
    if g.kind == "number":
        target = int(g.answer)
        guesses = GameGuess.query.filter_by(round_id=g.id).order_by(GameGuess.id).all()
        if guesses:
            winner = min(guesses, key=lambda x: (abs(x.value - target), x.id))
    n = (GameRound.query.filter_by(id=g.id, status=LIVE)
         .update({"status": ENDED, "ended_at": datetime.utcnow(),
                  "winner_id": winner.user_id if winner else None,
                  "winner_name": winner.name if winner else None}, synchronize_session=False))
    db.session.commit()
    if not n:
        return None
    if g.kind == "unscramble":
        return f"⏰ Time's up! The word was {g.answer.upper()}."
    if not winner:
        return f"⏰ Time's up! The number was {g.answer}. Nobody guessed."
    if enabled():
        _pay(g, winner.user_id, winner.name)
    exact = "exactly" if winner.value == int(g.answer) else f"with {winner.value}"
    return f"⏰ The number was {g.answer}. {winner.name} was closest, {exact}!" + (f" +{g.xp} XP" if g.xp and enabled() else "")


def run_due(now=None) -> int:
    """Close the rounds whose time is up and post the result. Needs an app context."""
    from .models import db, GameRound
    now = now or datetime.utcnow()
    done = 0
    for g in GameRound.query.filter(GameRound.status == LIVE, GameRound.ends_at <= now).limit(50).all():
        try:
            text = close(g)
            if text:
                ref = group_ref.get(g.chat_id, g.bot_key)
                if ref is not None:
                    params = {"message_thread_id": g.topic_id} if g.topic_id else {}
                    group_ref.telegram_call(ref.token(), "sendMessage", chat_id=g.chat_id, text=text, **params)
                _forget()
                done += 1
        except Exception as exc:  # noqa: BLE001 - one group never stops the others
            db.session.rollback()
            log.warning("[games] round %s not closed: %s", g.id, exc)
    return done


def stop(ref, game_id) -> dict:
    from .models import db, GameRound
    n = (_scope(GameRound, ref).filter_by(id=game_id, status=LIVE)
         .update({"status": CANCELLED, "ended_at": datetime.utcnow()}, synchronize_session=False))
    db.session.commit()
    if not n:
        raise GameError("That game isn't running.", 409, "not_live")
    _forget(ref)
    return {"ok": True}


def overview(ref) -> dict:
    from .models import GameRound
    rows = _scope(GameRound, ref).order_by(GameRound.id.desc()).limit(20).all()
    return {"games": [g.to_dict() for g in rows], "kinds": list(KINDS), "open_minutes": list(OPEN_MINUTES),
            "settings": config(ref.section("games")), "builtin_words": len(WORDS), "kill_switch": not enabled()}
