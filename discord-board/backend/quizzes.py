"""Quizzes: a question bank, AI-written questions, rounds with answer buttons, XP and a leaderboard.
Works for the official bot and custom bots: messages go out over REST with the token of the
bot that serves the server. Same rules as the Telegram board's backend/quizzes.py (a copy,
not an import).

The bank holds questions an admin wrote and questions the AI wrote from the server's own
knowledge (knowledge base entries and files, website/X/YouTube sources, auto-responses marked
as AI knowledge). AI questions wait for approval unless the admin turns review off. A round
copies its question, so editing the bank never changes a round that is already out.

Members answer once each with a button. When the round closes the bot reveals the answer and
gives XP: xp_correct to everyone who was right and xp_first on top for the first. The round is
closed with a conditional update before XP is given, so XP is never paid twice.

run_due() is called by one loop in the official bot's process about every 30 seconds.

Kill switches: QUIZZES_ENABLED=0 stops posting, answering and closing (rounds that end
meanwhile are closed when it's back on). QUIZ_AI_ENABLED=0 stops AI writing only.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta

import discord
import requests
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

import discord_api
import plan_limits
from database import SessionLocal
from models import (AutoResponse, Guild, KnowledgeDocument, KnowledgeSource, QuizAnswer, QuizConfig, QuizQuestion,
                    QuizRound)
from social_alerts import AlertError as QuizError, _channel
from team_direct import bot_token_for

log = logging.getLogger(__name__)

SCHEDULED, LIVE, ENDED, CANCELLED = "scheduled", "live", "ended", "cancelled"
PENDING, READY = "pending", "ready"
Q_MAX, OPT_MAX, WHY_MAX = 300, 100, 300
EVERY_HOURS = (1, 3, 6, 12, 24, 48, 72, 168)
MIN_OPEN, MAX_OPEN = 1, 24 * 60
XP_FIRST_MAX, XP_CORRECT_MAX = 500, 100
BATCH = 5
MATERIAL_CHARS = 6000
MAX_TRIES = 3
AUTO_FAILS = 5
AWARD_MAX = 1000
LETTERS = "ABCD"
_rng = random.SystemRandom()
_busy: dict[int, float] = {}
_busy_lock = threading.Lock()


def _on(name) -> bool:
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "off", "no")


def enabled() -> bool:
    return _on("QUIZZES_ENABLED")


def ai_switched_on() -> bool:
    return _on("QUIZ_AI_ENABLED")


def _today() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d")


def _q(db, model, guild_id):
    return db.query(model).filter(model.guild_id == guild_id)


# ── Settings ─────────────────────────────────────────────────────────────────

def config(db, guild_id, create=False):
    c = db.get(QuizConfig, guild_id)
    if c is None and create:
        c = QuizConfig(guild_id=guild_id, auto=False, every_hours=24, open_minutes=10, xp_first=20, xp_correct=5,
                       ai_fill=False, review=True, use_files=True, use_sources=True, use_replies=True,
                       ai_batches=0, failures=0)
        db.add(c)
        db.flush()
    return c


def config_dict(c) -> dict:
    def iso(t):
        return t.isoformat() + "Z" if t else None
    if c is None:
        return {"auto": False, "every_hours": 24, "open_minutes": 10, "xp_first": 20, "xp_correct": 5,
                "channel_id": "", "ai_fill": False, "review": True, "use_files": True, "use_sources": True,
                "use_replies": True, "next_at": None, "last_error": None}
    return {"auto": c.auto, "every_hours": c.every_hours, "open_minutes": c.open_minutes, "xp_first": c.xp_first,
            "xp_correct": c.xp_correct, "channel_id": str(c.channel_id) if c.channel_id else "",
            "ai_fill": c.ai_fill, "review": c.review, "use_files": c.use_files, "use_sources": c.use_sources,
            "use_replies": c.use_replies, "next_at": iso(c.next_at) if c.auto else None, "last_error": c.last_error}


def number(value, lo, hi, what) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = None
    if n is None or not lo <= n <= hi:
        raise QuizError(f"{what} must be between {lo} and {hi}.")
    return n


def save_config(db, guild, body) -> QuizConfig:
    c = config(db, guild.id, create=True)
    was_auto, was_every = c.auto, c.every_hours
    every = number(body.get("every_hours", c.every_hours), 1, 168, "How often")
    if every not in EVERY_HOURS:
        raise QuizError("Choose how often from the list.")
    c.every_hours = every
    c.open_minutes = number(body.get("open_minutes", c.open_minutes), MIN_OPEN, MAX_OPEN, "Minutes open")
    c.xp_first = number(body.get("xp_first", c.xp_first), 0, XP_FIRST_MAX, "XP for the first correct answer")
    c.xp_correct = number(body.get("xp_correct", c.xp_correct), 0, XP_CORRECT_MAX, "XP for each correct answer")
    if body.get("channel_id") not in (None, "") and str(body["channel_id"]) != str(c.channel_id or ""):
        c.channel_id = _channel(db, guild, body["channel_id"])
    for key in ("auto", "ai_fill", "review", "use_files", "use_sources", "use_replies"):
        if key in body:
            setattr(c, key, bool(body[key]))
    if c.auto and not c.channel_id:
        raise QuizError("Choose the channel for automatic quizzes.")
    if c.auto and (not was_auto or every != was_every or c.next_at is None):
        c.next_at = datetime.utcnow() + timedelta(minutes=10)   # the first one soon, so the admin sees it work
        c.failures, c.last_error = 0, None
    if not c.auto:
        c.next_at = None
    db.commit()
    return c


# ── The bank ─────────────────────────────────────────────────────────────────

def _norm(text) -> str:
    return re.sub(r"[\W_]+", " ", str(text or "").lower()).strip()


def clean_question(body):
    """(question, options, correct, explanation) or QuizError."""
    question = str(body.get("question") or "").strip()[:Q_MAX]
    if not question:
        raise QuizError("Write the question.")
    raw = body.get("options")
    if not isinstance(raw, list):
        raise QuizError("Give 2 to 4 answers.")
    options = [o for o in (str(x or "").strip()[:OPT_MAX] for x in raw) if o]
    if not 2 <= len(options) <= 4:
        raise QuizError("Give 2 to 4 answers.")
    if len({_norm(o) for o in options}) != len(options):
        raise QuizError("Two answers are the same.")
    correct = body.get("correct")
    if isinstance(correct, bool) or not isinstance(correct, int) or not 0 <= correct < len(options):
        raise QuizError("Mark the correct answer.")
    return question, options, correct, (str(body.get("explanation") or "").strip()[:WHY_MAX] or None)


def get_question(db, guild_id, question_id) -> QuizQuestion:
    q = _q(db, QuizQuestion, guild_id).filter(QuizQuestion.id == question_id).first()
    if q is None:
        raise QuizError("That question doesn't exist any more.", 404, "not_found")
    return q


def _bank_room(db, guild_id, adding=1) -> int:
    cap = plan_limits.limit(db, guild_id, "quiz_questions")
    if _q(db, QuizQuestion, guild_id).count() + adding > cap:
        raise QuizError(f"Your plan holds {cap} questions per server. Delete some or upgrade.", 402, "plan_limit_reached")
    return cap


def create_question(db, guild, user_id, body) -> QuizQuestion:
    question, options, correct, why = clean_question(body)
    _bank_room(db, guild.id)
    if any(_norm(t) == _norm(question) for (t,) in _q(db, QuizQuestion, guild.id).with_entities(QuizQuestion.question)):
        raise QuizError("That question is already in the bank.", 409, "duplicate")
    q = QuizQuestion(guild_id=guild.id, question=question, options=options, correct=correct, explanation=why,
                     origin="manual", status=READY, times_asked=0, created_by=user_id)
    db.add(q)
    db.commit()
    return q


def update_question(db, q, body) -> QuizQuestion:
    if {"question", "options", "correct", "explanation"} & set(body):
        q.question, q.options, q.correct, q.explanation = clean_question({
            "question": body.get("question", q.question), "options": body.get("options", q.options),
            "correct": body.get("correct", q.correct), "explanation": body.get("explanation", q.explanation)})
    if body.get("status") in (PENDING, READY):
        q.status = body["status"]
    db.commit()
    return q


def delete_question(db, q):
    db.delete(q)
    db.commit()


def approve_all(db, guild_id) -> int:
    n = (_q(db, QuizQuestion, guild_id).filter(QuizQuestion.status == PENDING)
         .update({"status": READY}, synchronize_session=False))
    db.commit()
    return n


# ── AI writing ───────────────────────────────────────────────────────────────

class _AllOn:
    use_files = use_sources = use_replies = True


def material(db, guild_id, c) -> list:
    """[(kind, id, label)] from the sources the admin allowed; disabled entries and sources left out."""
    out = []
    want_files, want_sources = c is None or c.use_files, c is None or c.use_sources
    rows = (_q(db, KnowledgeDocument, guild_id).filter(KnowledgeDocument.enabled.is_(True))
            .with_entities(KnowledgeDocument.id, KnowledgeDocument.title, KnowledgeDocument.source_id).limit(200).all())
    src_ids = [s for _, _, s in rows if s]
    off = set()
    if src_ids:
        off = {s.id for s in db.query(KnowledgeSource).filter(KnowledgeSource.id.in_(src_ids)) if s.enabled is False}
    for doc_id, title, src in rows:
        if (src and (not want_sources or src in off)) or (not src and not want_files):
            continue
        out.append(("source" if src else "file", doc_id, title))
    if c is None or c.use_replies:
        for r in (_q(db, AutoResponse, guild_id).filter(AutoResponse.enabled.is_(True),
                                                        AutoResponse.use_as_ai_knowledge.is_(True)).limit(100)):
            out.append(("reply", r.id, r.trigger))
    return out


def material_counts(db, guild_id) -> dict:
    items = material(db, guild_id, _AllOn())
    return {k: sum(1 for kind, *_ in items if kind == k) for k in ("file", "source", "reply")}


def _excerpts(db, items) -> list:
    picked, total = [], 0
    for kind, item_id, name in _rng.sample(items, min(len(items), 6)):
        if kind == "reply":
            r = db.get(AutoResponse, item_id)
            text = f"Q: {r.trigger}\nA: {r.response}" if r else ""
            label = f"Auto-response: {name}"
        else:
            d = db.get(KnowledgeDocument, item_id)
            text = ((d.content_text or d.content) if d else "") or ""
            label = f"{'Source' if kind == 'source' else 'Knowledge'}: {name}"
        text = text.strip()
        if len(text) < 80:
            continue
        room = min(2500, MATERIAL_CHARS - total)
        if room < 300:
            break
        start = _rng.randrange(0, max(1, len(text) - room)) if len(text) > room else 0
        chunk = text[start:start + room]
        picked.append((label[:150], chunk))
        total += len(chunk)
    return picked


_SYSTEM = ("You write multiple-choice quiz questions for an online community. Use only facts stated in the "
           "material you are given. Every question has exactly one correct answer that the material proves. "
           "Answers are short (under 80 characters). Never use 'all of the above' or 'none of the above'. "
           "Don't ask about file names, page layout, publication dates or the material itself. "
           "Reply with JSON only.")


def _prompt(passages, count, avoid) -> str:
    body = "\n\n".join(f"[{label}]\n{text}" for label, text in passages)
    skip = "\n".join(f"- {q}" for q in avoid[:20])
    return (f"Material:\n{body}\n\n"
            + (f"Don't repeat these questions:\n{skip}\n\n" if skip else "")
            + f"Write {count} questions. Reply with this JSON and nothing else:\n"
            '{"questions":[{"question":"...","options":["...","...","...","..."],"answer":0,'
            '"why":"one short sentence","from":"the [label] the fact came from"}]}')


def parse_questions(raw) -> list:
    """Questions from the model's reply. Anything that doesn't pass the same checks as a typed one is dropped."""
    text = str(raw or "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return []
    out = []
    for item in (data.get("questions") if isinstance(data, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        try:
            question, options, correct, why = clean_question({
                "question": item.get("question"), "options": item.get("options"),
                "correct": item.get("answer"), "explanation": item.get("why")})
        except QuizError:
            continue
        if re.search(r"\b(all|none) of the above\b", " ".join(options), re.I):
            continue
        out.append({"question": question, "options": options, "correct": correct, "explanation": why,
                    "source": str(item.get("from") or "").strip("[] ")[:160] or None})
    return out


def _call_ai(guild_id, system, prompt):
    import ai
    result = ai.complete(system, prompt, max_tokens=1400, guild_id=guild_id)
    return result.text if result else None


def ai_status(db, guild_id, c) -> dict:
    cap = plan_limits.limit(db, guild_id, "quiz_ai_batches")
    left = max(0, cap - ((c.ai_batches or 0) if c and c.ai_day == _today() else 0))
    if not enabled() or not ai_switched_on():
        return {"available": False, "reason": "paused", "left": left}
    return {"available": True, "reason": None, "left": left}


def _claim(guild_id) -> bool:
    now = time.monotonic()
    with _busy_lock:
        if now - _busy.get(guild_id, 0) < 90:
            return False
        _busy[guild_id] = now
        return True


def _release(guild_id):
    with _busy_lock:
        _busy.pop(guild_id, None)


def generate(db, guild, count=BATCH, user_id=None) -> list:
    """Ask the AI for questions from the server's knowledge. Returns the new questions."""
    if not enabled() or not ai_switched_on():
        raise QuizError("AI questions are paused for maintenance.", 503, "paused")
    count = number(count, 1, 10, "Questions")
    c = config(db, guild.id, create=True)
    items = material(db, guild.id, c)
    if not items:
        db.commit()
        raise QuizError("There's nothing to write questions from yet. Add knowledge, sources or auto-responses first.",
                        409, "no_material")
    used = (c.ai_batches or 0) if c.ai_day == _today() else 0
    cap = plan_limits.limit(db, guild.id, "quiz_ai_batches")
    if used >= cap:
        raise QuizError(f"You've used today's {cap} AI batches for this server. Try again tomorrow.", 429, "daily_cap")
    _bank_room(db, guild.id, 1)
    if not _claim(guild.id):
        raise QuizError("The AI is already writing questions for this server. Wait a moment.", 429, "busy")
    try:
        c.ai_day, c.ai_batches = _today(), used + 1            # counted before the call: a failure still costs
        db.commit()
        passages = _excerpts(db, items)
        if not passages:
            raise QuizError("The knowledge here is too short to write questions from.", 409, "no_material")
        existing = [t for (t,) in _q(db, QuizQuestion, guild.id).with_entities(QuizQuestion.question)]
        try:
            raw = _call_ai(guild.id, _SYSTEM, _prompt(passages, count, existing[-20:]))
        except Exception:  # noqa: BLE001
            log.exception("quiz AI call failed for guild %s", guild.id)
            raw = None
        if not raw:
            raise QuizError("The AI didn't answer. Try again in a moment.", 502, "provider_failed")
        seen = {_norm(t) for t in existing}
        room = plan_limits.limit(db, guild.id, "quiz_questions") - len(existing)
        made = []
        for item in parse_questions(raw)[:count]:
            if _norm(item["question"]) in seen or len(made) >= room:
                continue
            seen.add(_norm(item["question"]))
            q = QuizQuestion(guild_id=guild.id, origin="ai", times_asked=0, status=PENDING if c.review else READY,
                             created_by=user_id, **item)
            db.add(q)
            made.append(q)
        db.commit()
        if not made:
            raise QuizError("The AI's questions didn't pass the checks. Try again.", 502, "nothing_usable")
        return made
    finally:
        _release(guild.id)


# ── What the server sees ─────────────────────────────────────────────────────

def _plain(text) -> str:
    return discord.utils.escape_markdown(text or "")


def embed(r) -> dict:
    lines = [f"**{_plain(r.question)}**", ""]
    lines += [f"**{LETTERS[i]}.** {_plain(o)}" for i, o in enumerate(r.options or [])]
    lines.append("")
    if r.status == LIVE:
        import calendar
        ts = calendar.timegm(r.ends_at.timetuple())
        lines.append(f"Answers: {r.answer_count or 0} · Closes <t:{ts}:R>")
        if r.xp_first or r.xp_correct:
            lines.append(f"First correct answer: +{r.xp_first + r.xp_correct} XP · Correct: +{r.xp_correct} XP"
                         if r.xp_correct else f"First correct answer: +{r.xp_first} XP")
    elif r.status == CANCELLED:
        lines.append("This quiz was cancelled.")
    else:
        lines.append(f"✅ Answer: **{LETTERS[r.correct]}.** {_plain(r.options[r.correct])}")
        if r.explanation:
            lines.append(_plain(r.explanation))
        lines.append("")
        if r.first_user_id:
            lines.append(f"🥇 First: <@{r.first_user_id}>")
        lines.append(f"{r.correct_count or 0} of {r.answer_count or 0} got it right.")
    return {"title": "🧠 Quiz", "description": "\n".join(lines)[:4000],
            "color": 0x4A9EF5 if r.status == LIVE else 0x6B7280}


def _buttons(r) -> list:
    if r.status != LIVE:
        return []
    return [{"type": 1, "components": [{"type": 2, "style": 2, "label": LETTERS[i], "custom_id": f"gz:qz:{r.id}:{i}"}
                                       for i in range(len(r.options))]}]


def _problem(exc) -> tuple[str, bool]:
    code = getattr(getattr(exc, "response", None), "status_code", 0)
    if code == 404:
        return "The channel doesn't exist any more.", True
    if code in (401, 403):
        return "The bot can't post in that channel. Give it View Channel, Send Messages and Embed Links there.", True
    return "Discord didn't answer.", False


def _edit(db, guild, r):
    if r.message_id:
        try:
            discord_api.edit_message(r.channel_id, r.message_id, bot_token_for(db, guild),
                                     {"embeds": [embed(r)], "components": _buttons(r)})
        except requests.RequestException as exc:
            log.info("quiz round %s not refreshed: %s", r.id, exc.__class__.__name__)
    r.shown_answers = r.answer_count or 0
    db.commit()


# ── Rounds ───────────────────────────────────────────────────────────────────

def get_round(db, guild_id, round_id) -> QuizRound:
    r = _q(db, QuizRound, guild_id).filter(QuizRound.id == round_id).first()
    if r is None:
        raise QuizError("That quiz doesn't exist.", 404, "not_found")
    return r


def _queue_room(db, guild_id):
    cap = plan_limits.limit(db, guild_id, "quiz_queued")
    if _q(db, QuizRound, guild_id).filter(QuizRound.status.in_((SCHEDULED, LIVE))).count() >= cap:
        raise QuizError(f"Your plan allows {cap} upcoming or running quizzes per server. "
                        "Wait for one to finish or upgrade.", 402, "plan_limit_reached")


def _new_round(q, c, channel_id, post_at, automatic=False, open_minutes=None) -> QuizRound:
    return QuizRound(guild_id=q.guild_id, question_id=q.id, question=q.question, options=list(q.options),
                     correct=q.correct, explanation=q.explanation, channel_id=channel_id, status=SCHEDULED,
                     automatic=automatic, post_at=post_at, open_minutes=open_minutes or (c.open_minutes if c else 10),
                     xp_first=c.xp_first if c else 20, xp_correct=c.xp_correct if c else 5,
                     correct_count=0, answer_count=0, shown_answers=0, tries=0)


def _parse_when(value):
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise QuizError("That time isn't valid.")
    if t.tzinfo:
        t = (t - t.utcoffset()).replace(tzinfo=None)
    now = datetime.utcnow()
    if t < now - timedelta(minutes=1) or t > now + timedelta(days=60):
        raise QuizError("Pick a time within the next 60 days.")
    return t


def schedule(db, guild, user_id, body) -> QuizRound:
    """Post a question now, or schedule it."""
    if not enabled():
        raise QuizError("Quizzes are paused for maintenance.", 503, "paused")
    q = get_question(db, guild.id, body.get("question_id"))
    if q.status != READY:
        raise QuizError("Approve the question before asking it.", 409, "not_ready")
    c = config(db, guild.id)
    minutes = number(body.get("open_minutes", c.open_minutes if c else 10), MIN_OPEN, MAX_OPEN, "Minutes open")
    raw_channel = body.get("channel_id") or (c.channel_id if c else None)
    if not raw_channel:
        raise QuizError("Choose a channel.")
    channel = _channel(db, guild, raw_channel)
    post_at = _parse_when(body.get("post_at"))
    _queue_room(db, guild.id)
    r = _new_round(q, c, channel, post_at or datetime.utcnow(), open_minutes=minutes)
    db.add(r)
    db.commit()
    if post_at is None:
        ok, problem = _post(db, guild, r)
        if not ok:
            db.delete(r)
            db.commit()
            raise QuizError(problem[0], 502, "discord")
    return r


def _view(r, **changes):
    from types import SimpleNamespace
    keys = ("id", "question", "options", "correct", "explanation", "status", "ends_at", "answer_count",
            "correct_count", "xp_first", "xp_correct", "first_user_id", "first_name")
    return SimpleNamespace(**{**{k: getattr(r, k) for k in keys}, **changes})


def _post(db, guild, r):
    """Send the round. (ok, (problem, permanent) | None)."""
    now = datetime.utcnow()
    ends = now + timedelta(minutes=r.open_minutes)
    view = _view(r, status=LIVE, ends_at=ends)
    token = bot_token_for(db, guild)
    try:
        sent = discord_api.post_message(r.channel_id, token, "", _buttons(view), embeds=[embed(view)])
    except requests.RequestException as exc:
        return False, _problem(exc)
    won = (db.query(QuizRound).filter_by(id=r.id, status=SCHEDULED)
           .update({"status": LIVE, "ends_at": ends, "message_id": int(sent["id"]), "post_at": now},
                   synchronize_session=False))
    if not won:                         # cancelled while it was being sent
        db.rollback()
        try:
            discord_api.delete_message(r.channel_id, int(sent["id"]), token)
        except requests.RequestException:
            pass
        return True, None
    if r.question_id:
        db.query(QuizQuestion).filter_by(id=r.question_id).update(
            {"times_asked": QuizQuestion.times_asked + 1}, synchronize_session=False)
    db.commit()
    db.refresh(r)
    return True, None


def cancel(db, guild, r):
    was = r.status
    if not db.query(QuizRound).filter(QuizRound.id == r.id, QuizRound.status.in_((SCHEDULED, LIVE))).update(
            {"status": CANCELLED}, synchronize_session=False):
        db.rollback()
        raise QuizError("That quiz is already over.", 409, "over")
    db.commit()
    db.refresh(r)
    if was == LIVE:
        _edit(db, guild, r)


def end_now(db, guild, r):
    if not enabled():
        raise QuizError("Quizzes are paused for maintenance.", 503, "paused")
    if r.status != LIVE or not close(db, guild, r):
        raise QuizError("That quiz isn't running.", 409, "not_live")


def close(db, guild, r) -> bool:
    """Reveal the answer and give XP. False when someone else already closed it."""
    import leveling
    if not db.query(QuizRound).filter_by(id=r.id, status=LIVE).update({"status": ENDED}, synchronize_session=False):
        db.rollback()
        return False
    db.commit()
    db.refresh(r)
    rows = (db.query(QuizAnswer).filter_by(round_id=r.id, is_correct=True)
            .order_by(QuizAnswer.created_at, QuizAnswer.id).limit(AWARD_MAX).all())
    for a in rows:
        bonus = r.xp_first if r.first_user_id and a.user_id == r.first_user_id else 0
        amount = (r.xp_correct or 0) + (bonus or 0)
        if amount > 0:
            try:
                leveling.add_xp(db, r.guild_id, a.user_id, amount, a.name, reason=f"quiz:{r.id}")
                db.commit()
            except Exception:  # noqa: BLE001 - one bad row must not stop the others
                db.rollback()
                log.exception("quiz XP for %s not saved", a.user_id)
    if r.message_id:
        _edit(db, guild, r)
    return True


def answer(round_id: int, guild_id: int, user_id: int, name: str, choice: int) -> str:
    """The text for the person who pressed a button. Sync; opens its own session."""
    db = SessionLocal()
    try:
        r = db.get(QuizRound, round_id)
        if r is None or r.guild_id != guild_id:
            return "This quiz doesn't exist any more."
        if not enabled():
            return "Quizzes are paused right now. Try again later."
        if r.status != LIVE or (r.ends_at and r.ends_at <= datetime.utcnow()):
            return "This quiz has closed."
        if not 0 <= choice < len(r.options or []):
            return "That answer isn't on the list."
        if db.query(QuizAnswer).filter_by(round_id=r.id, user_id=user_id).first():
            return "You've already answered. The answer is shown when the quiz closes."
        right = choice == r.correct
        db.add(QuizAnswer(round_id=r.id, guild_id=r.guild_id, user_id=user_id, name=(name or "")[:120],
                          choice=choice, is_correct=right))
        try:
            db.flush()
        except IntegrityError:          # pressed twice at once
            db.rollback()
            return "You've already answered. The answer is shown when the quiz closes."
        counts = {"answer_count": QuizRound.answer_count + 1}
        if right:
            counts["correct_count"] = QuizRound.correct_count + 1
        # Conditional on still live: if the quiz closed meanwhile, this answer would never be paid.
        if not db.query(QuizRound).filter_by(id=r.id, status=LIVE).update(counts, synchronize_session=False):
            db.rollback()
            return "This quiz has closed."
        first = right and db.query(QuizRound).filter(QuizRound.id == r.id, QuizRound.first_user_id.is_(None)).update(
            {"first_user_id": user_id, "first_name": (name or "")[:120]}, synchronize_session=False)
        db.commit()
        if not right:
            return "Not this time. The answer is shown when the quiz closes."
        xp = (r.xp_correct or 0) + (r.xp_first if first else 0)
        tail = f" You get {xp} XP when the quiz closes." if xp else ""
        return ("Correct, and you were first!" if first else "Correct!") + tail
    finally:
        db.close()
        SessionLocal.remove()


class QuizButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gz:qz:(?P<rid>\d+):(?P<i>\d)"):
    """An answer button. Only answers the person who pressed it, so any bot identity may run it."""

    def __init__(self, rid: int, i: int) -> None:
        super().__init__(discord.ui.Button(label=LETTERS[i] if i < len(LETTERS) else "?",
                                           style=discord.ButtonStyle.secondary, custom_id=f"gz:qz:{rid}:{i}"))
        self.rid, self.i = rid, i

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["rid"]), int(match["i"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        text = await asyncio.to_thread(answer, self.rid, interaction.guild_id or 0, user.id,
                                       getattr(user, "display_name", None) or user.name, self.i)
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ── Dashboard overview ───────────────────────────────────────────────────────

def leaders(db, guild_id, days=30, limit=10) -> list:
    since = datetime.utcnow() - timedelta(days=days)
    rows = (db.query(QuizAnswer.user_id, func.max(QuizAnswer.name), func.count())
            .filter(QuizAnswer.guild_id == guild_id, QuizAnswer.is_correct.is_(True), QuizAnswer.created_at >= since)
            .group_by(QuizAnswer.user_id).order_by(func.count().desc()).limit(limit).all())
    return [{"id": str(u), "name": n or "Member", "correct": c} for u, n, c in rows]


def overview(db, guild) -> dict:
    c = config(db, guild.id)
    questions = (_q(db, QuizQuestion, guild.id).order_by(QuizQuestion.status, QuizQuestion.id.desc()).limit(1000).all())
    upcoming = (_q(db, QuizRound, guild.id).filter(QuizRound.status.in_((SCHEDULED, LIVE)))
                .order_by(QuizRound.post_at).all())
    recent = (_q(db, QuizRound, guild.id).filter(QuizRound.status.in_((ENDED, CANCELLED)))
              .order_by(QuizRound.id.desc()).limit(15).all())
    plan = plan_limits.plan_of(db, guild.id)
    return {"config": config_dict(c), "questions": [q.to_dict() for q in questions],
            "rounds": [r.to_dict() for r in upcoming + recent], "leaders": leaders(db, guild.id),
            "material": material_counts(db, guild.id), "ai": ai_status(db, guild.id, c),
            "limits": {"bank": plan_limits.limit(db, guild.id, "quiz_questions"),
                       "queued": plan_limits.limit(db, guild.id, "quiz_queued"),
                       "ai_batches": plan_limits.limit(db, guild.id, "quiz_ai_batches"), "plan": plan},
            "kill_switch": not enabled()}


# ── The loop ─────────────────────────────────────────────────────────────────

def _pick_question(db, guild_id):
    ready = _q(db, QuizQuestion, guild_id).filter(QuizQuestion.status == READY)
    low = ready.order_by(QuizQuestion.times_asked).first()
    if low is None:
        return None
    return _rng.choice(ready.filter(QuizQuestion.times_asked == low.times_asked).limit(50).all())


def _give_up(db, guild, c, why):
    """Automatic quizzes stop after AUTO_FAILS failures in a row; the owner is told once."""
    c.failures = (c.failures or 0) + 1
    c.last_error = why[:300]
    if c.failures >= AUTO_FAILS:
        c.auto, c.next_at = False, None
        if guild.owner_id:
            import access
            access.notify(db, guild.owner_id, "Automatic quizzes stopped",
                          f"Automatic quizzes in {guild.name} stopped after {AUTO_FAILS} tries: {why} "
                          "Turn them back on in AI & Integrations → Quizzes.", "warning")
    db.commit()


def run_auto(db, guild, c, now) -> bool:
    c.next_at = now + timedelta(hours=c.every_hours)
    db.commit()
    if _q(db, QuizRound, guild.id).filter(QuizRound.status == LIVE, QuizRound.automatic.is_(True)).first():
        return False                    # the last one is still open: wait for the next turn
    if not c.channel_id:
        _give_up(db, guild, c, "No channel is chosen.")
        return False
    q = _pick_question(db, guild.id)
    if q is None and c.ai_fill:
        try:
            generate(db, guild)
        except QuizError as exc:
            c.last_error = exc.message[:300]
            db.commit()
        q = _pick_question(db, guild.id)
    if q is None:
        pending = _q(db, QuizQuestion, guild.id).filter(QuizQuestion.status == PENDING).count()
        _give_up(db, guild, c, "Approve the questions waiting for review." if pending
                 else "The question bank is empty. Add questions or let AI write them.")
        return False
    r = _new_round(q, c, c.channel_id, now, automatic=True)
    db.add(r)
    db.commit()
    ok, problem = _post(db, guild, r)
    if not ok:
        r.status = CANCELLED
        db.commit()
        _give_up(db, guild, c, problem[0])
        return False
    c.failures, c.last_error = 0, None
    db.commit()
    ready = _q(db, QuizQuestion, guild.id).filter(QuizQuestion.status == READY).count()
    pending = _q(db, QuizQuestion, guild.id).filter(QuizQuestion.status == PENDING).count()
    if c.ai_fill and ready < 3 and pending < 10:     # top up for the next turns, at most once per post
        try:
            generate(db, guild)
        except QuizError as exc:
            log.info("quiz top-up for %s skipped: %s", guild.id, exc.message)
    return True


def _post_due(db, guild, r, now) -> bool:
    """A scheduled round's time has come. Up to MAX_TRIES, then it's cancelled and the owner told."""
    ok, problem = _post(db, guild, r)
    if ok:
        return True
    r.tries = (r.tries or 0) + 1
    if r.tries >= MAX_TRIES or problem[1]:
        r.status = CANCELLED
        if guild.owner_id:
            import access
            access.notify(db, guild.owner_id, "A quiz wasn't posted",
                          f"The quiz \"{r.question[:80]}\" in {guild.name} couldn't be posted: {problem[0]}", "warning")
    else:
        r.post_at = now + timedelta(minutes=(2, 10)[r.tries - 1])
    db.commit()
    return False


def run_due(now: datetime | None = None) -> dict:
    """Close what has ended, post what is due, refresh counts, run automatic quizzes."""
    stats = {"posted": 0, "closed": 0, "refreshed": 0, "auto": 0}
    if not enabled():
        return stats
    now = now or datetime.utcnow()
    db = SessionLocal()

    def each(ids, key, act, model=QuizRound):
        for row_id in ids:
            try:
                row = db.get(model, row_id)
                guild = db.get(Guild, row.guild_id)
                if guild is None or not guild.is_served:     # the bot was removed: nothing can be posted there
                    if model is QuizConfig:
                        row.auto, row.next_at = False, None
                    elif row.status in (SCHEDULED, LIVE):
                        row.status = CANCELLED
                    db.commit()
                    continue
                if act(guild, row) is not False:
                    stats[key] += 1
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("quiz %s %s failed", key, row_id)

    def ids(query):
        return [row_id for (row_id,) in query.with_entities(QuizRound.id).limit(20).all()]

    try:
        each(ids(db.query(QuizRound).filter(QuizRound.status == LIVE, QuizRound.ends_at <= now)
                 .order_by(QuizRound.ends_at)), "closed", lambda guild, r: close(db, guild, r))
        each(ids(db.query(QuizRound).filter(QuizRound.status == SCHEDULED, QuizRound.post_at <= now)
                 .order_by(QuizRound.post_at)), "posted", lambda guild, r: _post_due(db, guild, r, now))
        each(ids(db.query(QuizRound).filter(QuizRound.status == LIVE, QuizRound.answer_count != QuizRound.shown_answers)),
             "refreshed", lambda guild, r: _edit(db, guild, r))
        each([g for (g,) in db.query(QuizConfig.guild_id).filter(QuizConfig.auto.is_(True), QuizConfig.next_at <= now)
              .order_by(QuizConfig.next_at).limit(5).all()],
             "auto", lambda guild, c: run_auto(db, guild, c, now), QuizConfig)
        return stats
    finally:
        db.close()
        SessionLocal.remove()
