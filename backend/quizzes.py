"""Quizzes: a question bank, AI-written questions, rounds with answer buttons, XP and a leaderboard.
Works for official and custom bots (group_ref). The Discord board has its own copy of the
same rules (discord-board/backend/quizzes.py).

The bank holds questions an admin wrote and questions the AI wrote from the group's own
knowledge (uploaded files, website/X/YouTube sources, auto replies marked as AI knowledge).
AI questions wait for approval unless the admin turns review off. A round copies its
question, so editing the bank never changes a round that is already out.

Members answer once each with a button. When the round closes the bot reveals the answer
and gives XP: xp_correct to everyone who was right and xp_first on top for the first.
The round is closed with a conditional update before XP is given, so XP is never paid twice.

run_due() is called by the scheduler loop about once a minute: it posts scheduled rounds,
closes rounds whose time is up, refreshes answer counts and runs automatic quizzes.

Kill switches: QUIZZES_ENABLED=0 stops posting, answering and closing (rounds that end
meanwhile are closed when it's back on). QUIZ_AI_ENABLED=0 stops AI writing only.
"""
import asyncio
import html
import json
import logging
import os
import random
import re
from datetime import datetime, timedelta

from . import group_ref, retry_policy

log = logging.getLogger(__name__)

SCHEDULED, LIVE, ENDED, CANCELLED = "scheduled", "live", "ended", "cancelled"
PENDING, READY = "pending", "ready"
Q_MAX, OPT_MAX, WHY_MAX = 300, 100, 300
EVERY_HOURS = (1, 3, 6, 12, 24, 48, 72, 168)
MIN_OPEN, MAX_OPEN = 1, 24 * 60
XP_FIRST_MAX, XP_CORRECT_MAX = 500, 100
BANK = {"free": 50, "pro": 500, "enterprise": 1000}
QUEUED = {"free": 3, "pro": 20, "enterprise": 50}          # scheduled + live rounds at once
AI_BATCHES = {"free": 3, "pro": 20, "enterprise": 50}      # AI batches per group per UTC day
BATCH = 5                       # questions per AI batch
MATERIAL_CHARS = 6000
MAX_TRIES = 3
AUTO_FAILS = 5
AWARD_MAX = 1000                # correct answers paid per round
LETTERS = "ABCD"
_rng = random.SystemRandom()


class QuizError(Exception):
    def __init__(self, message, status=400, code="invalid"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def _on(name):
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "off", "no")


def enabled():
    return _on("QUIZZES_ENABLED")


def ai_switched_on():
    if not _on("QUIZ_AI_ENABLED"):
        return False
    try:
        from .ai_preview import ai_enabled
        return ai_enabled()
    except Exception:  # noqa: BLE001 - platform config unreachable: assume on, the call itself will tell
        return True


def _owner(ref):
    from .models import db, User
    return db.session.get(User, ref.owner_id) if ref.owner_id else None


def plan_of(ref):
    from .engagement import _is_paid
    user = _owner(ref)
    return (user.subscription_tier if user.subscription_tier in BANK else "pro") if _is_paid(user) else "free"


def _scope(model, ref):
    return model.query.filter_by(chat_id=ref.chat_id, bot_key=ref.bot_key)


def _today():
    return datetime.utcnow().strftime("%Y-%m-%d")


# ── Settings ─────────────────────────────────────────────────────────────────

def config(ref, create=False):
    from .models import db, QuizConfig
    c = _scope(QuizConfig, ref).first()
    if c is None and create:
        c = QuizConfig(chat_id=ref.chat_id, bot_key=ref.bot_key, owner_user_id=ref.owner_id, auto=False,
                       every_hours=24, open_minutes=10, xp_first=20, xp_correct=5, ai_fill=False, review=True,
                       use_files=True, use_sources=True, use_replies=True, ai_batches=0, failures=0)
        db.session.add(c)
        db.session.flush()
    return c


def config_dict(c):
    def iso(t):
        return t.isoformat() + "Z" if t else None
    if c is None:
        return {"auto": False, "every_hours": 24, "open_minutes": 10, "xp_first": 20, "xp_correct": 5,
                "topic_id": None, "ai_fill": False, "review": True, "use_files": True, "use_sources": True,
                "use_replies": True, "next_at": None, "last_error": None}
    return {"auto": c.auto, "every_hours": c.every_hours, "open_minutes": c.open_minutes, "xp_first": c.xp_first,
            "xp_correct": c.xp_correct, "topic_id": c.topic_id, "ai_fill": c.ai_fill, "review": c.review,
            "use_files": c.use_files, "use_sources": c.use_sources, "use_replies": c.use_replies,
            "next_at": iso(c.next_at) if c.auto else None, "last_error": c.last_error}


def number(value, lo, hi, what):
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = None
    if n is None or not lo <= n <= hi:
        raise QuizError(f"{what} must be between {lo} and {hi}.")
    return n


def _topic(value):
    if value in (None, "", 0, "0"):
        return None
    if not str(value).lstrip("-").isdigit():
        raise QuizError("That topic isn't valid.")
    return int(value)


def save_config(ref, body):
    from .models import db
    c = config(ref, create=True)
    was_auto, was_every = c.auto, c.every_hours
    every = number(body.get("every_hours", c.every_hours), 1, 168, "How often")
    if every not in EVERY_HOURS:
        raise QuizError("Choose how often from the list.")
    c.every_hours = every
    c.open_minutes = number(body.get("open_minutes", c.open_minutes), MIN_OPEN, MAX_OPEN, "Minutes open")
    c.xp_first = number(body.get("xp_first", c.xp_first), 0, XP_FIRST_MAX, "XP for the first correct answer")
    c.xp_correct = number(body.get("xp_correct", c.xp_correct), 0, XP_CORRECT_MAX, "XP for each correct answer")
    if "topic_id" in body:
        c.topic_id = _topic(body.get("topic_id"))
    for key in ("auto", "ai_fill", "review", "use_files", "use_sources", "use_replies"):
        if key in body:
            setattr(c, key, bool(body[key]))
    if c.auto and (not was_auto or every != was_every or c.next_at is None):
        c.next_at = datetime.utcnow() + timedelta(minutes=10)   # the first one soon, so the admin sees it work
        c.failures, c.last_error = 0, None
    if not c.auto:
        c.next_at = None
    db.session.commit()
    return c


# ── The bank ─────────────────────────────────────────────────────────────────

def _norm(text):
    return re.sub(r"[\W_]+", " ", str(text or "").lower()).strip()


def clean_question(body):
    """(question, options, correct, explanation) or QuizError."""
    question = str(body.get("question") or "").strip()[:Q_MAX]
    if not question:
        raise QuizError("Write the question.")
    raw = body.get("options")
    if not isinstance(raw, list):
        raise QuizError("Give 2 to 4 answers.")
    options = [str(o or "").strip()[:OPT_MAX] for o in raw]
    options = [o for o in options if o]
    if not 2 <= len(options) <= 4:
        raise QuizError("Give 2 to 4 answers.")
    if len({_norm(o) for o in options}) != len(options):
        raise QuizError("Two answers are the same.")
    correct = body.get("correct")
    if isinstance(correct, bool) or not isinstance(correct, int) or not 0 <= correct < len(options):
        raise QuizError("Mark the correct answer.")
    return question, options, correct, (str(body.get("explanation") or "").strip()[:WHY_MAX] or None)


def get_question(ref, question_id):
    from .models import QuizQuestion
    q = _scope(QuizQuestion, ref).filter_by(id=question_id).first()
    if q is None:
        raise QuizError("That question doesn't exist any more.", 404, "not_found")
    return q


def _bank_room(ref, adding=1):
    from .models import QuizQuestion
    cap = BANK[plan_of(ref)]
    if _scope(QuizQuestion, ref).count() + adding > cap:
        raise QuizError(f"Your plan holds {cap} questions per group. Delete some or upgrade.", 403, "PLAN_LIMIT_REACHED")
    return cap


def create_question(ref, user_id, body):
    from .models import db, QuizQuestion
    question, options, correct, why = clean_question(body)
    _bank_room(ref)
    if any(_norm(t) == _norm(question) for (t,) in _scope(QuizQuestion, ref).with_entities(QuizQuestion.question)):
        raise QuizError("That question is already in the bank.", 409, "duplicate")
    q = QuizQuestion(chat_id=ref.chat_id, bot_key=ref.bot_key, question=question, options=options, correct=correct,
                     explanation=why, origin="manual", status=READY, times_asked=0, created_by=user_id)
    db.session.add(q)
    db.session.commit()
    return q


def update_question(ref, q, body):
    from .models import db
    if {"question", "options", "correct", "explanation"} & set(body):
        q.question, q.options, q.correct, q.explanation = clean_question({
            "question": body.get("question", q.question), "options": body.get("options", q.options),
            "correct": body.get("correct", q.correct), "explanation": body.get("explanation", q.explanation)})
    if body.get("status") in (PENDING, READY):
        q.status = body["status"]
    db.session.commit()
    return q


def delete_question(q):
    from .models import db
    db.session.delete(q)
    db.session.commit()


def approve_all(ref):
    from .models import db, QuizQuestion
    n = _scope(QuizQuestion, ref).filter_by(status=PENDING).update({"status": READY}, synchronize_session=False)
    db.session.commit()
    return n


# ── AI writing ───────────────────────────────────────────────────────────────

def material(ref, c):
    """[(label, text)] from the sources the admin allowed, AI-hidden sources left out."""
    from .models import AutoResponse, KnowledgeDocument, KnowledgeSource
    out = []
    docs = (KnowledgeDocument.query.filter_by(telegram_group_id=ref.chat_id) if ref.bot_key == "official"
            else KnowledgeDocument.query.filter_by(group_id=ref.row.id))
    want_files, want_sources = c is None or c.use_files, c is None or c.use_sources
    rows = docs.with_entities(KnowledgeDocument.id, KnowledgeDocument.filename, KnowledgeDocument.source_id).limit(200).all()
    off = set()
    src_ids = [s for _, _, s in rows if s]
    if src_ids:
        off = {s.id for s in KnowledgeSource.query.filter(KnowledgeSource.id.in_(src_ids)).all() if s.enabled is False}
    for doc_id, name, src in rows:
        if (src and (not want_sources or src in off)) or (not src and not want_files):
            continue
        out.append(("source" if src else "file", doc_id, name))
    if c is None or c.use_replies:
        replies = (AutoResponse.query.filter_by(telegram_group_id=ref.chat_id) if ref.bot_key == "official"
                   else AutoResponse.query.filter_by(group_id=ref.row.id))
        for r in replies.filter_by(is_enabled=True, use_as_ai_knowledge=True).limit(100).all():
            out.append(("reply", r.id, r.trigger_text))
    return out


def material_counts(ref, c):
    items = material(ref, _AllOn())
    return {k: sum(1 for kind, *_ in items if kind == k) for k in ("file", "source", "reply")}


class _AllOn:
    use_files = use_sources = use_replies = True


def _excerpts(items):
    """Pick a few random passages, about MATERIAL_CHARS in all, each labelled with where it came from."""
    from .models import db, AutoResponse, KnowledgeDocument
    picked, total = [], 0
    for kind, item_id, name in _rng.sample(items, min(len(items), 6)):
        if kind == "reply":
            r = db.session.get(AutoResponse, item_id)
            text = f"Q: {r.trigger_text}\nA: {r.response_text}" if r else ""
            label = f"Auto reply: {name}"
        else:
            d = db.session.get(KnowledgeDocument, item_id)
            text = (d.content_text if d else "") or ""
            label = f"{'Source' if kind == 'source' else 'File'}: {name}"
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


def _prompt(passages, count, avoid):
    body = "\n\n".join(f"[{label}]\n{text}" for label, text in passages)
    skip = "\n".join(f"- {q}" for q in avoid[:20])
    return (f"Material:\n{body}\n\n"
            + (f"Don't repeat these questions:\n{skip}\n\n" if skip else "")
            + f"Write {count} questions. Reply with this JSON and nothing else:\n"
            '{"questions":[{"question":"...","options":["...","...","...","..."],"answer":0,'
            '"why":"one short sentence","from":"the [label] the fact came from"}]}')


def parse_questions(raw):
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


def _resolve_ai(ref):
    from .assistant.ai_key_resolver import resolve_ai_provider_for_group, QuotaExceededError, PlatformCostLimitError
    from .engagement import _is_paid
    try:
        if ref.bot_key == "official":
            resolved = resolve_ai_provider_for_group(ref.owner_id, telegram_group_id=ref.chat_id)
        else:
            resolved = resolve_ai_provider_for_group(ref.owner_id, group_id=ref.row.id)
    except QuotaExceededError as exc:
        raise QuizError(str(exc), 429, "quota")
    except PlatformCostLimitError as exc:
        raise QuizError(str(exc), 503, "platform_budget")
    if not resolved.get("api_key"):
        raise QuizError("No AI is set up for this group. Add a key under AI & Integrations → Knowledge Base.", 409, "no_provider")
    if resolved.get("source") == "platform" and not _is_paid(_owner(ref)):
        raise QuizError("AI questions use the platform AI on Pro, or your own AI key on any plan.", 403, "PLAN_LIMIT_REACHED")
    return resolved


def _call_ai(resolved, system, prompt):
    from flask import current_app
    from .bot_features.knowledge_base import KnowledgeBaseSystem
    kb = KnowledgeBaseSystem(current_app._get_current_object())
    key = {"provider": resolved["provider"], "api_key": resolved["api_key"],
           "base_url": resolved.get("base_url"), "model_name": resolved.get("model")}
    if key["provider"] == "anthropic":
        coro = kb._generate_anthropic(key, system, prompt, max_tokens=1400)
    elif key["provider"] == "gemini":
        coro = kb._generate_gemini(key, system, prompt, max_tokens=1400)
    else:
        coro = kb._generate_openai_compatible(key, system, prompt, key["provider"], max_tokens=1400)
    return asyncio.run(coro)


def ai_status(ref, c):
    """{available, reason, left} for the dashboard, without calling the AI."""
    from .engagement import _is_paid
    from .models import UserApiKey
    left = AI_BATCHES[plan_of(ref)] - ((c.ai_batches or 0) if c and c.ai_day == _today() else 0)
    if not enabled() or not ai_switched_on():
        return {"available": False, "reason": "paused", "left": max(0, left)}
    if not _is_paid(_owner(ref)) and not UserApiKey.query.filter_by(user_id=ref.owner_id, is_active=True).first():
        return {"available": False, "reason": "plan", "left": max(0, left)}
    return {"available": True, "reason": None, "left": max(0, left)}


def generate(ref, count=BATCH, user_id=None):
    """Ask the AI for questions from the group's knowledge. Returns (new questions, note)."""
    from .ai_preview import claim, estimate_tokens, release
    from .models import db, QuizQuestion, User
    if not enabled() or not ai_switched_on():
        raise QuizError("AI questions are paused for maintenance.", 503, "paused")
    count = number(count, 1, 10, "Questions")
    c = config(ref, create=True)
    items = material(ref, c)
    if not items:
        db.session.commit()
        raise QuizError("There's nothing to write questions from yet. Add files, sources or auto replies first.",
                        409, "no_material")
    used = (c.ai_batches or 0) if c.ai_day == _today() else 0
    cap = AI_BATCHES[plan_of(ref)]
    if used >= cap:
        raise QuizError(f"You've used today's {cap} AI batches for this group. Try again tomorrow.", 429, "daily_cap")
    _bank_room(ref, 1)
    resolved = _resolve_ai(ref)
    lock = f"quiz:{ref.bot_key}:{ref.chat_id}"
    if not claim(lock):
        raise QuizError("The AI is already writing questions for this group. Wait a moment.", 429, "busy")
    try:
        c.ai_day, c.ai_batches = _today(), used + 1            # counted before the call: a failure still costs
        db.session.commit()
        passages = _excerpts(items)
        if not passages:
            raise QuizError("The knowledge here is too short to write questions from.", 409, "no_material")
        existing = [t for (t,) in _scope(QuizQuestion, ref).with_entities(QuizQuestion.question)]
        prompt = _prompt(passages, count, existing[-20:])
        try:
            raw = _call_ai(resolved, _SYSTEM, prompt)
        except Exception:  # noqa: BLE001
            log.exception("quiz AI call failed for %s", ref.chat_id)
            raw = None
        if not raw:
            raise QuizError("The AI didn't answer. Try again in a moment.", 502, "provider_failed")
        if resolved.get("source") == "platform":
            try:
                from .assistant.ai_key_resolver import record_token_usage
                record_token_usage(db.session.get(User, ref.owner_id), estimate_tokens(prompt, raw))
            except Exception:  # noqa: BLE001
                db.session.rollback()
        seen = {_norm(t) for t in existing}
        room = BANK[plan_of(ref)] - len(existing)
        made = []
        for item in parse_questions(raw)[:count]:
            if _norm(item["question"]) in seen or len(made) >= room:
                continue
            seen.add(_norm(item["question"]))
            q = QuizQuestion(chat_id=ref.chat_id, bot_key=ref.bot_key, origin="ai", times_asked=0,
                             status=PENDING if c.review else READY, created_by=user_id, **item)
            db.session.add(q)
            made.append(q)
        db.session.commit()
        if not made:
            raise QuizError("The AI's questions didn't pass the checks. Try again.", 502, "nothing_usable")
        return made
    finally:
        release(lock)


# ── What the group sees ──────────────────────────────────────────────────────

def _local(t, tz):
    from zoneinfo import ZoneInfo
    try:
        return f"{t.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo(tz)):%H:%M}"
    except Exception:  # noqa: BLE001 - an unknown timezone name
        return f"{t:%H:%M} UTC"


def _who(user_id, name):
    name = html.escape(name or "Member")
    return name if name.startswith("@") else f'<a href="tg://user?id={user_id}">{name}</a>'


def text(r, tz="UTC"):
    lines = ["🧠 <b>Quiz</b>", "", f"<b>{html.escape(r.question)}</b>", ""]
    lines += [f"{LETTERS[i]}. {html.escape(o)}" for i, o in enumerate(r.options or [])]
    lines.append("")
    if r.status == LIVE:
        lines.append(f"Answers: {r.answer_count or 0} · Closes at {_local(r.ends_at, tz)}")
        if r.xp_first or r.xp_correct:
            lines.append(f"First correct answer: +{r.xp_first + r.xp_correct} XP · Correct: +{r.xp_correct} XP"
                         if r.xp_correct else f"First correct answer: +{r.xp_first} XP")
    elif r.status == CANCELLED:
        lines.append("This quiz was cancelled.")
    else:
        lines.append(f"✅ Answer: {LETTERS[r.correct]}. {html.escape(r.options[r.correct])}")
        if r.explanation:
            lines.append(html.escape(r.explanation))
        lines.append("")
        if r.first_user_id:
            lines.append(f"🥇 First: {_who(r.first_user_id, r.first_name)}")
        lines.append(f"{r.correct_count or 0} of {r.answer_count or 0} got it right.")
    return "\n".join(lines)


def _view(r, **changes):
    from types import SimpleNamespace
    keys = ("id", "question", "options", "correct", "explanation", "status", "ends_at", "answer_count",
            "correct_count", "xp_first", "xp_correct", "first_user_id", "first_name")
    return SimpleNamespace(**{**{k: getattr(r, k) for k in keys}, **changes})


def _keyboard(r):
    if r.status != LIVE:
        return {"inline_keyboard": []}
    return {"inline_keyboard": [[{"text": LETTERS[i], "callback_data": f"qz:{r.id}:{i}"} for i in range(len(r.options))]]}


def _edit(ref, r):
    from .models import db
    if r.message_id:
        ok, err = group_ref.telegram_call(
            ref.token(), "editMessageText", timeout=8, chat_id=r.chat_id, message_id=r.message_id,
            text=text(r, ref.timezone), parse_mode="HTML", reply_markup=_keyboard(r))
        if not ok and "not modified" not in str(err).lower():
            log.info("[quizzes] round %s not refreshed: %s", r.id, err)
    r.shown_answers = r.answer_count or 0
    db.session.commit()


# ── Rounds ───────────────────────────────────────────────────────────────────

def get_round(ref, round_id):
    from .models import QuizRound
    r = _scope(QuizRound, ref).filter_by(id=round_id).first()
    if r is None:
        raise QuizError("That quiz doesn't exist.", 404, "not_found")
    return r


def _queue_room(ref):
    from .models import QuizRound
    cap = QUEUED[plan_of(ref)]
    if _scope(QuizRound, ref).filter(QuizRound.status.in_((SCHEDULED, LIVE))).count() >= cap:
        raise QuizError(f"Your plan allows {cap} upcoming or running quizzes per group. Wait for one to finish or upgrade.",
                        403, "PLAN_LIMIT_REACHED")


def _new_round(ref, q, c, post_at, topic_id, automatic=False, open_minutes=None):
    from .models import QuizRound
    return QuizRound(chat_id=ref.chat_id, bot_key=ref.bot_key, owner_user_id=ref.owner_id, question_id=q.id,
                     question=q.question, options=list(q.options), correct=q.correct, explanation=q.explanation,
                     topic_id=topic_id, status=SCHEDULED,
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


def schedule(ref, user_id, body):
    """Post a question now, or schedule it. Returns the round."""
    from .models import db
    if not enabled():
        raise QuizError("Quizzes are paused for maintenance.", 503, "paused")
    q = get_question(ref, body.get("question_id"))
    if q.status != READY:
        raise QuizError("Approve the question before asking it.", 409, "not_ready")
    c = config(ref)
    minutes = number(body.get("open_minutes", c.open_minutes if c else 10), MIN_OPEN, MAX_OPEN, "Minutes open")
    topic = _topic(body["topic_id"]) if "topic_id" in body else (c.topic_id if c else None)
    post_at = _parse_when(body.get("post_at"))
    _queue_room(ref)
    r = _new_round(ref, q, c, post_at or datetime.utcnow(), topic, open_minutes=minutes)
    db.session.add(r)
    db.session.commit()
    if post_at is None:
        ok, err = _post(ref, r)
        if not ok:
            db.session.delete(r)
            db.session.commit()
            raise QuizError(retry_policy.friendly(err), 502, "telegram")
    return r


def _post(ref, r):
    """Send the round to the group. (ok, error)."""
    from .models import db, QuizQuestion, QuizRound
    now = datetime.utcnow()
    ends = now + timedelta(minutes=r.open_minutes)
    view = _view(r, status=LIVE, ends_at=ends)         # the row changes only once the message is out
    params = {"message_thread_id": r.topic_id} if r.topic_id else {}
    ok, res = group_ref.telegram_call(ref.token(), "sendMessage", chat_id=r.chat_id, text=text(view, ref.timezone),
                                      parse_mode="HTML", reply_markup=_keyboard(view), **params)
    if not ok:
        return False, res
    won = QuizRound.query.filter_by(id=r.id, status=SCHEDULED).update(
        {"status": LIVE, "ends_at": ends, "message_id": res.get("message_id"), "post_at": now},
        synchronize_session=False)
    if not won:                         # cancelled while it was being sent
        db.session.rollback()
        group_ref.telegram_call(ref.token(), "deleteMessage", timeout=6, chat_id=r.chat_id, message_id=res.get("message_id"))
        return True, None
    if r.question_id:
        QuizQuestion.query.filter_by(id=r.question_id).update(
            {"times_asked": QuizQuestion.times_asked + 1}, synchronize_session=False)
    ref.log("quiz_posted", f"Quiz posted: {r.question[:80]}")
    db.session.commit()
    db.session.refresh(r)
    return True, None


def cancel(ref, r):
    from .models import db, QuizRound
    was = r.status
    if not QuizRound.query.filter(QuizRound.id == r.id, QuizRound.status.in_((SCHEDULED, LIVE))).update(
            {"status": CANCELLED}, synchronize_session=False):
        db.session.rollback()
        raise QuizError("That quiz is already over.", 409, "over")
    db.session.commit()
    db.session.refresh(r)
    if was == LIVE:
        _edit(ref, r)


def end_now(ref, r):
    if not enabled():
        raise QuizError("Quizzes are paused for maintenance.", 503, "paused")
    if r.status != LIVE or not close(ref, r):
        raise QuizError("That quiz isn't running.", 409, "not_live")


def close(ref, r):
    """Reveal the answer and give XP. False when someone else already closed it."""
    from .member_xp import grant
    from .models import db, QuizAnswer, QuizRound
    if not QuizRound.query.filter_by(id=r.id, status=LIVE).update({"status": ENDED}, synchronize_session=False):
        db.session.rollback()
        return False
    db.session.commit()
    db.session.refresh(r)
    rows = (QuizAnswer.query.filter_by(round_id=r.id, is_correct=True)
            .order_by(QuizAnswer.created_at, QuizAnswer.id).limit(AWARD_MAX).all())
    for a in rows:
        bonus = r.xp_first if r.first_user_id and str(a.user_id) == str(r.first_user_id) else 0
        grant(ref, a.user_id, a.name, (r.xp_correct or 0) + (bonus or 0), f"quiz:{r.id}")
    ref.log("quiz_ended", f"Quiz closed: {r.correct_count or 0} of {r.answer_count or 0} right")
    db.session.commit()
    if r.message_id:
        _edit(ref, r)
    return True


def answer(round_id, chat_id, user_id, name, choice):
    """The text for the person who pressed a button. Needs an app context."""
    from sqlalchemy.exc import IntegrityError
    from .models import db, QuizAnswer, QuizRound
    r = db.session.get(QuizRound, round_id)
    if r is None or r.chat_id != str(chat_id):
        return "This quiz doesn't exist any more."
    if not enabled():
        return "Quizzes are paused right now. Try again later."
    if r.status != LIVE or (r.ends_at and r.ends_at <= datetime.utcnow()):
        return "This quiz has closed."
    if not 0 <= choice < len(r.options or []):
        return "That answer isn't on the list."
    if QuizAnswer.query.filter_by(round_id=r.id, user_id=user_id).first():
        return "You've already answered. The answer is shown when the quiz closes."
    right = choice == r.correct
    db.session.add(QuizAnswer(round_id=r.id, chat_id=r.chat_id, bot_key=r.bot_key, user_id=user_id,
                              name=(name or "")[:120], choice=choice, is_correct=right))
    try:
        db.session.flush()
    except IntegrityError:              # pressed twice at once
        db.session.rollback()
        return "You've already answered. The answer is shown when the quiz closes."
    counts = {"answer_count": QuizRound.answer_count + 1}
    if right:
        counts["correct_count"] = QuizRound.correct_count + 1
    # Conditional on still live: if the quiz closed meanwhile, this answer would never be paid.
    if not QuizRound.query.filter_by(id=r.id, status=LIVE).update(counts, synchronize_session=False):
        db.session.rollback()
        return "This quiz has closed."
    first = right and QuizRound.query.filter(QuizRound.id == r.id, QuizRound.first_user_id.is_(None)).update(
        {"first_user_id": user_id, "first_name": (name or "")[:120]}, synchronize_session=False)
    db.session.commit()
    if not right:
        return "Not this time. The answer is shown when the quiz closes."
    xp = (r.xp_correct or 0) + (r.xp_first if first else 0)
    tail = f" You get {xp} XP when the quiz closes." if xp else ""
    return ("Correct, and you were first!" if first else "Correct!") + tail


def register(application, app):
    """Add the answer buttons to a bot. Must be registered before its catch-all button handler."""
    from telegram.ext import CallbackQueryHandler

    async def press(update, context):
        query = update.callback_query
        user, chat = query.from_user, query.message.chat if query.message else None
        _, round_id, choice = query.data.split(":")

        def work():
            with app.app_context():
                return answer(int(round_id), chat.id, user.id,
                              f"@{user.username}" if user.username else user.full_name, int(choice))
        reply = await asyncio.to_thread(work) if chat else "Open the quiz in its group."
        await query.answer(reply, show_alert=True)
    application.add_handler(CallbackQueryHandler(press, pattern=r"^qz:\d+:\d$"))


# ── Dashboard overview ───────────────────────────────────────────────────────

def leaders(ref, days=30, limit=10):
    from sqlalchemy import func
    from .models import db, QuizAnswer
    since = datetime.utcnow() - timedelta(days=days)
    rows = (db.session.query(QuizAnswer.user_id, func.max(QuizAnswer.name), func.count())
            .filter(QuizAnswer.chat_id == ref.chat_id, QuizAnswer.bot_key == ref.bot_key,
                    QuizAnswer.is_correct.is_(True), QuizAnswer.created_at >= since)
            .group_by(QuizAnswer.user_id).order_by(func.count().desc()).limit(limit).all())
    return [{"id": str(u), "name": n or "Member", "correct": c} for u, n, c in rows]


def overview(ref):
    from .models import QuizQuestion, QuizRound
    c = config(ref)
    questions = (_scope(QuizQuestion, ref).order_by(QuizQuestion.status, QuizQuestion.id.desc()).limit(1000).all())
    upcoming = (_scope(QuizRound, ref).filter(QuizRound.status.in_((SCHEDULED, LIVE)))
                .order_by(QuizRound.post_at).all())
    recent = (_scope(QuizRound, ref).filter(QuizRound.status.in_((ENDED, CANCELLED)))
              .order_by(QuizRound.id.desc()).limit(15).all())
    plan = plan_of(ref)
    return {"config": config_dict(c), "questions": [q.to_dict() for q in questions],
            "rounds": [r.to_dict() for r in upcoming + recent], "leaders": leaders(ref),
            "material": material_counts(ref, c), "ai": ai_status(ref, c),
            "limits": {"bank": BANK[plan], "queued": QUEUED[plan], "ai_batches": AI_BATCHES[plan], "plan": plan},
            "kill_switch": not enabled()}


# ── The loop ─────────────────────────────────────────────────────────────────

def _pick_question(ref):
    from .models import QuizQuestion
    ready = _scope(QuizQuestion, ref).filter_by(status=READY)
    low = ready.order_by(QuizQuestion.times_asked).first()
    if low is None:
        return None
    pool = ready.filter_by(times_asked=low.times_asked).limit(50).all()
    return _rng.choice(pool)


def _give_up(ref, c, why):
    """Automatic quizzes stop after AUTO_FAILS failures in a row; the owner is told once."""
    from .models import db
    c.failures = (c.failures or 0) + 1
    c.last_error = why[:300]
    if c.failures >= AUTO_FAILS:
        c.auto, c.next_at = False, None
        retry_policy.notify_owner(c.owner_user_id, "quiz", "Automatic quizzes stopped",
                                  f"Automatic quizzes in {ref.title} stopped after {AUTO_FAILS} tries: {why} "
                                  "Turn them back on in AI & Integrations → Quizzes.",
                                  group_id=ref.chat_id, ref=f"quiz-auto:{c.id}")
    db.session.commit()


def run_auto(ref, c, now):
    from .models import db, QuizQuestion, QuizRound
    c.next_at = now + timedelta(hours=c.every_hours)
    db.session.commit()
    if _scope(QuizRound, ref).filter_by(status=LIVE, automatic=True).first():
        return False                    # the last one is still open: wait for the next turn
    q = _pick_question(ref)
    if q is None and c.ai_fill:
        try:
            generate(ref)
        except QuizError as exc:
            c.last_error = exc.message[:300]
            db.session.commit()
        q = _pick_question(ref)
    if q is None:
        pending = _scope(QuizQuestion, ref).filter_by(status=PENDING).count()
        _give_up(ref, c, "Approve the questions waiting for review." if pending
                 else "The question bank is empty. Add questions or let AI write them.")
        return False
    r = _new_round(ref, q, c, now, c.topic_id, automatic=True)
    db.session.add(r)
    db.session.commit()
    ok, err = _post(ref, r)
    if not ok:
        r.status = CANCELLED
        db.session.commit()
        _give_up(ref, c, retry_policy.friendly(err))
        return False
    c.failures, c.last_error = 0, None
    db.session.commit()
    ready = _scope(QuizQuestion, ref).filter_by(status=READY).count()
    pending = _scope(QuizQuestion, ref).filter_by(status=PENDING).count()
    if c.ai_fill and ready < 3 and pending < 10:     # top up for the next turns, at most once per post
        try:
            generate(ref)
        except QuizError as exc:
            log.info("[quizzes] top-up for %s skipped: %s", ref.chat_id, exc.message)
    return True


def _post_due(ref, r, now):
    """A scheduled round's time has come. Up to MAX_TRIES, then it's cancelled and the owner told."""
    from .models import db
    ok, err = _post(ref, r)
    if ok:
        return True
    r.tries = (r.tries or 0) + 1
    if r.tries >= MAX_TRIES or retry_policy.is_permanent(err):
        r.status = CANCELLED
        retry_policy.notify_owner(r.owner_user_id, "quiz", "A quiz wasn't posted",
                                  f"The quiz \"{r.question[:80]}\" in {ref.title} couldn't be posted: "
                                  f"{retry_policy.friendly(err)}", group_id=ref.chat_id, ref=f"quiz:{r.id}")
    else:
        r.post_at = now + timedelta(minutes=(2, 10)[r.tries - 1])
    db.session.commit()
    return False


def run_due(now=None):
    """Post what is due, close what has ended, refresh counts, run automatic quizzes."""
    from .models import db, QuizConfig, QuizRound
    stats = {"posted": 0, "closed": 0, "refreshed": 0, "auto": 0}
    if not enabled():
        return stats
    now = now or datetime.utcnow()

    def each(ids, key, act, model=QuizRound):
        for row_id in ids:
            try:
                row = db.session.get(model, row_id)
                ref = group_ref.get(row.chat_id, row.bot_key)
                if ref is None:         # the bot was removed: nothing can be posted there
                    if model is QuizConfig:
                        row.auto, row.next_at = False, None
                    elif row.status in (SCHEDULED, LIVE):
                        row.status = CANCELLED
                    db.session.commit()
                    continue
                if act(ref, row) is not False:
                    stats[key] += 1
            except Exception:  # noqa: BLE001
                db.session.rollback()
                log.exception("quiz %s %s failed", key, row_id)

    def ids(q):
        return [row.id for row in q.with_entities(QuizRound.id).limit(20).all()]

    each(ids(QuizRound.query.filter(QuizRound.status == LIVE, QuizRound.ends_at <= now).order_by(QuizRound.ends_at)),
         "closed", close)
    each(ids(QuizRound.query.filter(QuizRound.status == SCHEDULED, QuizRound.post_at <= now).order_by(QuizRound.post_at)),
         "posted", lambda ref, r: _post_due(ref, r, now))
    each(ids(QuizRound.query.filter(QuizRound.status == LIVE, QuizRound.answer_count != QuizRound.shown_answers)),
         "refreshed", _edit)
    each([row.id for row in QuizConfig.query.with_entities(QuizConfig.id)
          .filter(QuizConfig.auto.is_(True), QuizConfig.next_at <= now)
          .order_by(QuizConfig.next_at).limit(5).all()], "auto", lambda ref, c: run_auto(ref, c, now), QuizConfig)
    return stats
