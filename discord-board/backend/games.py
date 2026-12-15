"""Skill mini-games for Discord servers (official + custom bots), the same two games as the
Telegram board's backend/games.py: XP for skill, never for luck. No bets, no stakes.

  * Unscramble: the bot posts a scrambled word; the first member to write it in that channel wins.
  * Guess the number: 1-100, 3 tries per member; when time is up the closest guess wins
    (the earliest on a tie).

Messages are checked only in a channel with a live game: the set of channels with one is read
in a single query at most every 5 seconds, and only while messages arrive. Winning is a conditional update.
One game at a time per server. Kill switch: GAMES_ENABLED=0 (no new games; live ones end
without XP).
"""
from __future__ import annotations

import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta

import requests

import discord_api
import leveling
import settings as settings_mod
from database import SessionLocal
from models import GameGuess, GameRound, Guild, GuildSettings
from social_alerts import AlertError as GameError, _channel
from team_direct import bot_token_for

log = logging.getLogger(__name__)

KEY = "games"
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
_WORD = re.compile(r"^[a-z]{3,20}$")
LIVE_TTL = 5                    # seconds: a new game is seen by the bot within this
_live = {"at": 0.0, "channels": {}}   # every channel with a live game -> round id, from one query
_cache_lock = threading.Lock()


def enabled() -> bool:
    return os.environ.get("GAMES_ENABLED", "1").strip().lower() not in ("0", "off", "false", "no")


def config(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    words = [w.strip().lower() for w in (raw.get("words") or []) if isinstance(w, str) and _WORD.match(w.strip().lower())]
    return {"words": sorted(set(words))[:CUSTOM_WORDS_MAX], "only_mine": bool(raw.get("only_mine")) and bool(words)}


def load(db, guild_id) -> dict:
    row = db.get(GuildSettings, guild_id)
    return config(((row.extra if row else None) or {}).get(KEY))


def save_words(db, guild, body) -> dict:
    raw = body.get("words") or []
    if isinstance(raw, str):
        raw = re.split(r"[\s,]+", raw)
    if not isinstance(raw, list):
        raise GameError("Write the words separated by commas.")
    bad = [w for w in raw if w and not _WORD.match(str(w).strip().lower())]
    if bad:
        raise GameError(f"Words are 3 to 20 letters, a to z only: {', '.join(map(str, bad[:3]))}")
    if len([w for w in raw if w]) > CUSTOM_WORDS_MAX:
        raise GameError(f"Up to {CUSTOM_WORDS_MAX} words.")
    return settings_mod.save_extra(db, guild.id, KEY, config({"words": raw, "only_mine": body.get("only_mine")}))


def scramble(word, rng=random) -> str:
    letters = list(word)
    for _ in range(10):
        rng.shuffle(letters)
        if "".join(letters) != word:
            break
    return "".join(letters).upper()


def _forget(channel_id=None):
    """Read the live set again on the next message (this process)."""
    with _cache_lock:
        _live["at"] = 0.0


def start(db, guild, body, rng=random) -> dict:
    kind = body.get("kind")
    try:
        minutes, xp = int(body.get("minutes")), int(body.get("xp", 0))
    except (TypeError, ValueError):
        raise GameError("Choose how long the game stays open and the XP.")
    if kind not in KINDS:
        raise GameError("Choose a game.")
    if minutes not in OPEN_MINUTES:
        raise GameError("Choose how long the game stays open.")
    if not 0 <= xp <= XP_MAX:
        raise GameError(f"XP must be between 0 and {XP_MAX}.")
    if not enabled():
        raise GameError("Mini-games are paused for maintenance.", 503, "kill_switch")
    channel_id = _channel(db, guild, body.get("channel_id"))
    if db.query(GameRound).filter_by(guild_id=guild.id, status=LIVE).first():
        raise GameError("A game is already running here. Wait for it to end or stop it.", 409, "live")
    if kind == "unscramble":
        cfg = load(db, guild.id)
        answer = rng.choice(cfg["words"] if cfg["only_mine"] else (list(WORDS) + cfg["words"]))
        text = f"🔤 Unscramble the word: **{scramble(answer, rng)}**\nFirst right answer wins {xp} XP. {minutes} min."
    else:
        answer = str(rng.randint(1, 100))
        text = (f"🔢 Guess the number from 1 to 100.\nWrite numbers here, {GUESSES_PER_MEMBER} tries each. "
                f"When time is up the closest guess wins {xp} XP. {minutes} min.")
    try:
        sent = discord_api.post_message(channel_id, bot_token_for(db, guild), text)
    except requests.RequestException:
        raise GameError("The bot can't post in that channel.", 502, "discord")
    g = GameRound(guild_id=guild.id, channel_id=channel_id, kind=kind, answer=answer, xp=xp, status=LIVE,
                  message_id=int(sent.get("id") or 0) or None, ends_at=datetime.utcnow() + timedelta(minutes=minutes))
    db.add(g)
    db.commit()
    _forget(channel_id)
    return g.to_dict()


def maybe_live(channel_id) -> bool:
    """In-memory check for the message path: False means no game here for sure, so skip the thread
    hop. True when the set is stale (answer() then reads it again) or the channel has a game."""
    with _cache_lock:
        return time.time() - _live["at"] >= LIVE_TTL or int(channel_id) in _live["channels"]


def has_live(db, channel_id):
    """The live round id in this channel, or None. One query for every server at most every
    LIVE_TTL seconds, and only while messages arrive: when no game runs anywhere it reads nothing."""
    now = time.time()
    with _cache_lock:
        if now - _live["at"] < LIVE_TTL:
            return _live["channels"].get(int(channel_id))
    rows = db.query(GameRound.channel_id, GameRound.id).filter(GameRound.status == LIVE).limit(5000).all()
    with _cache_lock:
        _live["channels"], _live["at"] = {int(c): r for c, r in rows}, now
        return _live["channels"].get(int(channel_id))


def answer(guild_id, channel_id, user_id, name, text):
    """A message in a channel that may have a live game. Returns text to reply with, or None. Sync."""
    if not enabled() or not text or len(text) > 25:
        return None
    if not maybe_live(channel_id):                      # the common case: no game, no session at all
        return None
    db = SessionLocal()
    try:
        rid = has_live(db, channel_id)
        if not rid:
            return None
        g = db.get(GameRound, rid)
        if g is None or g.status != LIVE or g.ends_at <= datetime.utcnow() or g.guild_id != int(guild_id):
            return None
        guess = text.strip().lower()
        if g.kind == "unscramble":
            if re.sub(r"[^a-z]", "", guess) != g.answer:
                return None
            won = (db.query(GameRound).filter_by(id=g.id, status=LIVE)
                   .update({"status": WON, "winner_id": int(user_id), "winner_name": (name or "")[:120],
                            "ended_at": datetime.utcnow()}, synchronize_session=False))
            db.commit()
            if not won:
                return None
            _forget(channel_id)
            _pay(db, g, user_id, name)
            return f"🎉 {name} got it: {g.answer.upper()}!" + (f" +{g.xp} XP" if g.xp else "")
        if not re.fullmatch(r"\d{1,3}", guess) or not 1 <= int(guess) <= 100:
            return None
        if db.query(GameGuess).filter_by(round_id=g.id, user_id=int(user_id)).count() >= GUESSES_PER_MEMBER:
            return None
        db.add(GameGuess(round_id=g.id, user_id=int(user_id), name=(name or "")[:120], value=int(guess)))
        db.commit()
        return None
    except Exception as exc:  # noqa: BLE001 - a game must never break message handling
        db.rollback()
        log.warning("game answer in %s failed: %s", guild_id, exc)
        return None
    finally:
        db.close()
        SessionLocal.remove()


def _pay(db, g, user_id, name):
    if g.xp:
        leveling.add_xp(db, g.guild_id, int(user_id), g.xp, name, f"game {g.kind}")
        db.commit()


def close(db, g) -> str | None:
    winner = None
    if g.kind == "number":
        target = int(g.answer)
        guesses = db.query(GameGuess).filter_by(round_id=g.id).order_by(GameGuess.id).all()
        if guesses:
            winner = min(guesses, key=lambda x: (abs(x.value - target), x.id))
    n = (db.query(GameRound).filter_by(id=g.id, status=LIVE)
         .update({"status": ENDED, "ended_at": datetime.utcnow(),
                  "winner_id": winner.user_id if winner else None,
                  "winner_name": winner.name if winner else None}, synchronize_session=False))
    db.commit()
    if not n:
        return None
    if g.kind == "unscramble":
        return f"⏰ Time's up! The word was {g.answer.upper()}."
    if not winner:
        return f"⏰ Time's up! The number was {g.answer}. Nobody guessed."
    if enabled():
        _pay(db, g, winner.user_id, winner.name)
    exact = "exactly" if winner.value == int(g.answer) else f"with {winner.value}"
    return f"⏰ The number was {g.answer}. {winner.name} was closest, {exact}!" + (f" +{g.xp} XP" if g.xp and enabled() else "")


def run_due(now=None) -> int:
    """Close the rounds whose time is up and post the result. One cheap indexed query when idle."""
    now = now or datetime.utcnow()
    db = SessionLocal()
    done = 0
    try:
        for g in db.query(GameRound).filter(GameRound.status == LIVE, GameRound.ends_at <= now).limit(50).all():
            try:
                text = close(db, g)
                if text:
                    guild = db.get(Guild, g.guild_id)
                    if guild is not None:
                        try:
                            discord_api.post_message(g.channel_id, bot_token_for(db, guild), text)
                        except requests.RequestException as exc:
                            log.info("game result not posted in %s: %s", g.guild_id, exc)
                    _forget(g.channel_id)
                    done += 1
            except Exception as exc:  # noqa: BLE001 - one server never stops the others
                db.rollback()
                log.warning("game %s not closed: %s", g.id, exc)
        return done
    finally:
        db.close()
        SessionLocal.remove()


def stop(db, guild, game_id) -> dict:
    g = db.query(GameRound).filter_by(id=game_id, guild_id=guild.id, status=LIVE).first()
    n = (db.query(GameRound).filter_by(id=game_id, guild_id=guild.id, status=LIVE)
         .update({"status": CANCELLED, "ended_at": datetime.utcnow()}, synchronize_session=False))
    db.commit()
    if not n:
        raise GameError("That game isn't running.", 409, "not_live")
    if g is not None:
        _forget(g.channel_id)
    return {"ok": True}


def overview(db, guild) -> dict:
    rows = db.query(GameRound).filter_by(guild_id=guild.id).order_by(GameRound.id.desc()).limit(20).all()
    return {"games": [g.to_dict() for g in rows], "kinds": list(KINDS), "open_minutes": list(OPEN_MINUTES),
            "settings": load(db, guild.id), "builtin_words": len(WORDS), "kill_switch": not enabled()}
