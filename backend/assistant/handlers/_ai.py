"""
AI call helpers using httpx (sync) for better connection pooling and HTTP/2.

Replaces requests-based calls from the original personal_assistant.py.
httpx.Client is used as a module-level singleton for connection reuse.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

from ._prompts import RESOLVE_DATETIME_SYSTEM

_log = logging.getLogger(__name__)

# Singleton httpx client — reuses TCP connections, supports HTTP/2
_client = httpx.Client(timeout=25.0, http2=False)

# Model fallback sequence — all use v1beta (system_instruction only supported there)
_GEMINI_MODEL_FALLBACKS = [
    "gemini-2.0-flash",
    "gemini-1.5-flash-001",
    "gemini-1.5-flash-latest",
    "gemini-1.5-pro-001",
    "gemini-pro",
]


def _gemini_post(api_key: str, preferred_model: str, system: str, user_msg: str, json_mode: bool) -> dict:
    """POST to Gemini v1beta API, trying preferred model then fallbacks on 404."""
    gen_cfg: dict = {"temperature": 0.1 if json_mode else 0.3, "candidateCount": 1}
    if json_mode:
        gen_cfg["responseMimeType"] = "application/json"

    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user_msg}]}],
        "generationConfig": gen_cfg,
    }

    candidates = [preferred_model] + [m for m in _GEMINI_MODEL_FALLBACKS if m != preferred_model]

    last_exc: Exception | None = None
    for model_id in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}"
        try:
            resp = _client.post(url, json=body)
            if resp.status_code == 404:
                _log.debug("Gemini 404 for %s — trying next", model_id)
                continue
            if not resp.is_success:
                _log.error("Gemini API error %d (%s): %s", resp.status_code, model_id, resp.text[:400])
            resp.raise_for_status()
            _log.info("Gemini OK: %s", model_id)
            return resp.json()
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response.status_code != 404:
                raise
        except Exception as exc:
            last_exc = exc
            raise

    raise last_exc or RuntimeError("All Gemini model candidates returned 404")


# OpenAI-compatible model fallback sequence.
# For Ollama: only tries the configured model (no cross-provider fallback makes sense).
# For OpenRouter/OpenAI: falls back to gpt-4o-mini variants.
_OPENROUTER_FALLBACKS = [
    "openai/gpt-4o-mini",   # gpt-4o-mini via OpenRouter
]


def _openai_compat_post(key_info: dict, api_key: str, preferred_model: str,
                        system: str, user_msg: str, json_mode: bool) -> str:
    """POST to OpenRouter (OpenAI-compatible) with model fallback."""
    base = key_info.get("base_url", "https://openrouter.ai/api/v1").rstrip("/")

    candidates = [preferred_model or "openai/gpt-4o-mini"] + [
        m for m in _OPENROUTER_FALLBACKS if m != preferred_model
    ]

    body_base: dict = {
        "temperature": 0.1 if json_mode else 0.3,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user_msg},
        ],
    }
    if json_mode:
        body_base["response_format"] = {"type": "json_object"}

    last_exc: Exception | None = None
    for model_id in candidates:
        try:
            resp = _client.post(
                f"{base}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "HTTP-Referer": "https://telegizer.com",
                    "X-Title": "Telegizer",
                },
                json={**body_base, "model": model_id},
            )
            if resp.status_code in (404, 400, 422):
                _log.debug("OpenAI-compat %d for %s — trying next", resp.status_code, model_id)
                last_exc = httpx.HTTPStatusError("", request=resp.request, response=resp)
                continue
            if not resp.is_success:
                _log.error("OpenAI-compat error %d (%s): %s", resp.status_code, model_id, resp.text[:400])
            resp.raise_for_status()
            _log.info("OpenAI-compat OK: %s", model_id)
            data = resp.json()
            answer = data["choices"][0]["message"]["content"].strip()
            _record_usage(key_info, (data.get("usage") or {}).get("total_tokens")
                          or (len(system) + len(user_msg) + len(answer)) // 4)
            return answer
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response.status_code not in (404, 400, 422):
                raise
        except Exception as exc:
            last_exc = exc
            raise

    raise last_exc or RuntimeError("All OpenAI-compat model candidates failed")


def _record_usage(key_info: dict, tokens: int) -> None:
    """Count platform AI against the user's daily allowance. Never raises."""
    if key_info.get("source") != "platform" or not key_info.get("user_id"):
        return
    try:
        from ...models import User
        from ..ai_key_resolver import record_token_usage
        user = User.query.get(key_info["user_id"])
        if user:
            record_token_usage(user, int(tokens))
    except Exception as exc:
        _log.warning("could not count AI use: %s", exc)


def _record_ai_error(provider: str, model: str, exc: Exception) -> None:
    """Log an AI failure to the Bot Health table. Never raises."""
    try:
        from ...health import record_bot_error
        record_bot_error("ai", f"{provider}:{model}", "ai", str(exc))
    except Exception:
        pass


def call_ai(key_info: dict, system: str, user_msg: str) -> str:
    """Call AI expecting a JSON response."""
    provider = key_info.get("provider", "gemini")
    api_key = key_info["api_key"]
    model = key_info.get("model", "gemini-1.5-flash-latest")

    _log.debug("call_ai provider=%s model=%s msg_len=%d", provider, model, len(user_msg))

    try:
        if provider == "gemini":
            resp = _gemini_post(api_key, model, system, user_msg, json_mode=True)
            return resp["candidates"][0]["content"]["parts"][0]["text"].strip()

        if provider == "anthropic":
            resp = _client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                json={
                    "model": model or "claude-haiku-4-5-20251001",
                    "max_tokens": 512,
                    "system": system,
                    "messages": [{"role": "user", "content": user_msg}],
                },
            )
            if not resp.is_success:
                _log.error("Anthropic API error %d: %s", resp.status_code, resp.text[:500])
            resp.raise_for_status()
            return resp.json()["content"][0]["text"].strip()

        return _openai_compat_post(key_info, api_key, model, system, user_msg, json_mode=True)
    except Exception as exc:
        _record_ai_error(provider, model, exc)
        raise


def call_ai_text(key_info: dict, system: str, user_msg: str) -> str:
    """Call AI expecting a plain-text response (not JSON)."""
    provider = key_info.get("provider", "gemini")
    api_key = key_info["api_key"]
    model = key_info.get("model", "gemini-1.5-flash-latest")

    try:
        if provider == "gemini":
            data = _gemini_post(api_key, model, system, user_msg, json_mode=False)
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()

        if provider == "anthropic":
            resp = _client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                json={
                    "model": model or "claude-haiku-4-5-20251001",
                    "max_tokens": 1024,
                    "system": system,
                    "messages": [{"role": "user", "content": user_msg}],
                },
            )
            if not resp.is_success:
                _log.error("Anthropic API error %d: %s", resp.status_code, resp.text[:500])
            resp.raise_for_status()
            return resp.json()["content"][0]["text"].strip()

        return _openai_compat_post(key_info, api_key, model, system, user_msg, json_mode=False)
    except Exception as exc:
        _record_ai_error(provider, model, exc)
        raise


def parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.IGNORECASE | re.MULTILINE)
    text = re.sub(r"\s*```\s*$", "", text.strip(), flags=re.MULTILINE)
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    raise ValueError(f"No valid JSON in AI response: {text[:200]!r}")


def _zone(name: Optional[str]):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return None


def local_time(dt: datetime, user_tz: Optional[str], fmt: str = "%b %d, %I:%M %p") -> str:
    """A stored (naive UTC) time as the user reads it on their own clock."""
    zone = _zone(user_tz) or timezone.utc
    label = "UTC" if (user_tz or "UTC") == "UTC" else user_tz.split("/")[-1].replace("_", " ") + " time"
    return dt.replace(tzinfo=timezone.utc).astimezone(zone).strftime(fmt) + f" {label}"


def _resolved(local: datetime, user_tz: Optional[str]) -> dict:
    """{"iso": naive UTC for storage, "human": the user's own clock}"""
    if local.tzinfo is None:
        local = local.replace(tzinfo=_zone(user_tz) or timezone.utc)
    utc = local.astimezone(timezone.utc).replace(tzinfo=None)
    return {"iso": utc.strftime("%Y-%m-%dT%H:%M:%S"), "human": local_time(utc, user_tz, "%A %d %B at %I:%M %p")}


def resolve_datetime(key_info: dict, hint: str, user_tz: Optional[str]) -> dict:
    if not (key_info or {}).get("api_key"):
        return fallback_datetime(hint, user_tz)
    zone = _zone(user_tz)
    now_str = datetime.now(zone or timezone.utc).strftime("%A %Y-%m-%d %H:%M")
    note = "" if zone else (f" The user named the timezone '{user_tz}': the current time given is UTC, "
                            "and iso must end with the UTC offset of that timezone.")
    prompt = f'The user\'s local date and time is {now_str}.{note}\nParse this date/time phrase: "{hint}"'
    try:
        raw = call_ai(key_info, RESOLVE_DATETIME_SYSTEM, prompt)
        iso = parse_json(raw).get("iso")
        if not iso:
            return fallback_datetime(hint, user_tz)
        return _resolved(datetime.fromisoformat(str(iso).replace("Z", "+00:00")), user_tz if zone else None)
    except Exception as exc:
        _log.warning("datetime resolve failed: %s — using fallback", exc)
        return fallback_datetime(hint, user_tz)


def fallback_datetime(hint: str, user_tz: Optional[str] = None) -> dict:
    """Common phrases without AI: "tomorrow 3pm", "friday at 10", "in 2 hours", "at 15:00"."""
    if not _zone(user_tz):
        user_tz = None
    now = datetime.now(_zone(user_tz)).replace(tzinfo=None)
    h = hint.lower()

    in_m = re.search(r"in\s+(\d+)\s*(minute|hour|day|week)s?", h)
    if in_m:
        n, unit = min(int(in_m.group(1)), 5000), in_m.group(2)
        utc = datetime.now(timezone.utc) + timedelta(**{unit + "s": n})
        return _resolved(utc, user_tz)

    clock = None
    time_m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", h) or re.search(r"\b(\d{1,2}):(\d{2})\b()", h) \
        or re.search(r"\bat\s+(\d{1,2})()()\b", h)
    if time_m:
        hour, minute, half = int(time_m.group(1)), int(time_m.group(2) or 0), time_m.group(3)
        if half:
            hour = hour % 12 + (12 if half == "pm" else 0)
        if hour > 23 or minute > 59:
            return {"iso": None, "human": hint}
        clock = (hour, minute)
    elif "noon" in h:
        clock = (12, 0)
    elif "midnight" in h:
        clock = (0, 0)

    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    day = next((d for d in weekdays if d in h), None)
    if "tomorrow" in h:
        target = now + timedelta(days=1)
    elif day:
        target = now + timedelta(days=(weekdays.index(day) - now.weekday()) % 7 or 7)
    elif "today" in h or clock:
        target = now
    else:
        return {"iso": None, "human": hint}
    hour, minute = clock or (12, 0)
    target = target.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if clock and target <= now and "today" not in h:  # "at 3pm" said at 5pm means tomorrow
        target += timedelta(days=1)
    return _resolved(target, user_tz)
