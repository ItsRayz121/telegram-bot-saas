"""Continue with Telegram, on the website.

The browser can't prove a Telegram identity by itself, so the official bot does it:

1. POST /api/auth/telegram/start: we make a short-lived sign-in request in Redis
   (`tglogin:<token>`, 10 minutes) and hand the browser two values: the token, which
   goes into the bot link t.me/<bot>?start=login_<token>, and a secret that never
   leaves the browser.
2. The person opens the link. The bot asks "Sign in on the website?" and shows which
   browser asked. Only a tap on "Yes" in their own private chat approves it; the bot
   stores their Telegram id, name and username on the request.
3. The browser polls POST /api/auth/telegram/poll with token + secret. Once approved,
   the request is deleted (single use) and we find the account the same way the Mini
   App does (users.telegram_user_id, then the linked-accounts table), or make one the
   same way the other sign-ups do (registration flag, signup IP/device limits,
   referral, 14-day Pro trial). 2FA still applies.

Why a secret as well as the token: the token is in a link someone could forward; the
secret is what turns an approval into a session, and only the browser that started
the request has it.

Kill switch: admin flag `telegram_signin_enabled` (button gone, start/poll refuse).
Needs Redis and the official bot's token + username; without them it reports off.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
from datetime import datetime

from flask import Blueprint, jsonify, request
from sqlalchemy.exc import IntegrityError

from ..config import Config
from ..middleware.rate_limit import rate_limit
from ..models import User, UserTelegramAccount, db

logger = logging.getLogger(__name__)

telegram_signin_bp = Blueprint("telegram_signin", __name__)

KEY_PREFIX = "tglogin:"
TTL_SECONDS = 600
START_PREFIX = "login_"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,40}$")


# ── State in Redis (shared with the official bot) ────────────────────────────
def _redis():
    try:
        from .auth import _get_redis
        return _get_redis()
    except Exception:  # noqa: BLE001
        return None


def _bot_username() -> str:
    return (getattr(Config, "TELEGRAM_BOT_USERNAME", "") or "").strip().lstrip("@")


def telegram_signin_available() -> bool:
    from .. import platform_config as pc
    if not pc.is_feature_enabled("telegram_signin_enabled"):
        return False
    if not _bot_username() or not getattr(Config, "TELEGRAM_BOT_TOKEN", ""):
        return False
    return _redis() is not None


def valid_token(token: str) -> bool:
    return bool(token) and bool(_TOKEN_RE.match(token))


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def load_request(token: str) -> dict | None:
    """The sign-in request for this token, or None when unknown or expired."""
    if not valid_token(token):
        return None
    r = _redis()
    if r is None:
        return None
    try:
        raw = r.get(KEY_PREFIX + token)
    except Exception:  # noqa: BLE001
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _save(token: str, data: dict) -> bool:
    """Update a request without extending its life (it must still exist)."""
    r = _redis()
    if r is None:
        return False
    key = KEY_PREFIX + token
    try:
        ttl = r.ttl(key)
        if ttl is None or ttl <= 0:
            return False
        return bool(r.set(key, json.dumps(data), ex=int(ttl), xx=True))
    except Exception:  # noqa: BLE001
        return False


def approve_request(token: str, tg_user) -> bool:
    """Called by the bot when the person taps Yes. False if expired or already decided."""
    data = load_request(token)
    if not data or data.get("st") != "pending":
        return False
    data["st"] = "approved"
    data["tg"] = {
        "id": str(tg_user.id),
        "username": getattr(tg_user, "username", None) or None,
        "first_name": getattr(tg_user, "first_name", "") or "",
        "last_name": getattr(tg_user, "last_name", "") or "",
    }
    return _save(token, data)


def deny_request(token: str) -> bool:
    data = load_request(token)
    if not data or data.get("st") != "pending":
        return False
    data["st"] = "denied"
    return _save(token, data)


def describe_browser(user_agent: str) -> str:
    """'Chrome on Windows', for the bot's confirmation. Rough on purpose."""
    ua = user_agent or ""
    browser = next((name for key, name in (
        ("Edg/", "Edge"), ("EdgiOS/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
        ("SamsungBrowser", "Samsung Internet"), ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"),
    ) if key in ua), "a browser")
    system = next((name for key, name in (
        ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
        ("Mac OS X", "Mac"), ("CrOS", "ChromeOS"), ("Linux", "Linux"),
    ) if key in ua), "")
    return f"{browser} on {system}" if system else browser


# ── Routes ───────────────────────────────────────────────────────────────────
def _refuse(message: str, code: str, status: int):
    return jsonify({"error": message, "code": code}), status


@telegram_signin_bp.route("/api/auth/telegram/config", methods=["GET"])
@rate_limit(requests_per_minute=60)
def telegram_signin_config():
    """Public: whether to show "Continue with Telegram"."""
    return jsonify({"enabled": telegram_signin_available()})


@telegram_signin_bp.route("/api/auth/telegram/start", methods=["POST"])
@rate_limit(requests_per_minute=10)
def telegram_signin_start():
    if not telegram_signin_available():
        return _refuse("Telegram sign-in is turned off right now. Use another way to sign in.",
                       "TELEGRAM_SIGNIN_DISABLED", 403)
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    ref = data.get("ref") if isinstance(data.get("ref"), str) else ""
    token = secrets.token_urlsafe(16)          # 22 chars; Telegram allows 64 in ?start=
    secret = secrets.token_urlsafe(32)
    state = {
        "st": "pending",
        "s": _hash(secret),
        "ref": ref.strip()[:32],
        "ua": describe_browser(request.headers.get("User-Agent", "")),
        "at": datetime.utcnow().isoformat(timespec="seconds"),
    }
    try:
        _redis().set(KEY_PREFIX + token, json.dumps(state), ex=TTL_SECONDS, nx=True)
    except Exception:  # noqa: BLE001
        logger.exception("telegram sign-in: could not store the request")
        return _refuse("Telegram sign-in is unavailable right now. Try again in a minute.",
                       "TELEGRAM_SIGNIN_UNAVAILABLE", 503)
    return jsonify({
        "token": token,
        "secret": secret,
        "url": f"https://t.me/{_bot_username()}?start={START_PREFIX}{token}",
        "expires_in": TTL_SECONDS,
    })


def _find_user(tg_id: str):
    user = User.query.filter_by(telegram_user_id=tg_id).first()
    if user is None:
        link = UserTelegramAccount.query.filter_by(telegram_user_id=tg_id).first()
        if link:
            user = db.session.get(User, link.user_id)
    return user


@telegram_signin_bp.route("/api/auth/telegram/poll", methods=["POST"])
@rate_limit(requests_per_minute=60)
def telegram_signin_poll():
    from .auth import (
        _check_totp_trusted, _finish_new_user, _get_client_ip, _hash_identifier,
        _ip_signup_block, _issue_full_session, _totp_pending_response,
    )

    if not telegram_signin_available():
        return _refuse("Telegram sign-in is turned off right now. Use another way to sign in.",
                       "TELEGRAM_SIGNIN_DISABLED", 403)
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    token = data.get("token") if isinstance(data.get("token"), str) else ""
    secret = data.get("secret") if isinstance(data.get("secret"), str) else ""

    state = load_request(token)
    if state is None or not secret or not hmac.compare_digest(_hash(secret), str(state.get("s", ""))):
        return _refuse("This sign-in request expired. Press Continue with Telegram again.",
                       "TELEGRAM_REQUEST_EXPIRED", 410)
    if state.get("st") == "pending":
        return jsonify({"status": "pending"})
    if state.get("st") != "approved" or not isinstance(state.get("tg"), dict):
        try:
            _redis().delete(KEY_PREFIX + token)
        except Exception:  # noqa: BLE001
            pass
        return _refuse("Sign-in was cancelled in Telegram.", "TELEGRAM_DENIED", 403)

    # Single use: whoever deletes the request first gets the session.
    try:
        won = _redis().delete(KEY_PREFIX + token) == 1
    except Exception:  # noqa: BLE001
        won = False
    if not won:
        return _refuse("This sign-in request expired. Press Continue with Telegram again.",
                       "TELEGRAM_REQUEST_EXPIRED", 410)

    tg = state["tg"]
    tg_id = str(tg.get("id") or "")
    if not tg_id.isdigit():
        return _refuse("Telegram sign-in did not complete. Try again.", "TELEGRAM_RETRY", 409)
    first = (tg.get("first_name") or "")[:255]
    username = (tg.get("username") or None)

    user = _find_user(tg_id)
    created = False
    if user is None:
        from .. import platform_config as pc
        if not pc.is_feature_enabled("registrations_enabled"):
            return _refuse("New registrations are temporarily disabled. Please check back later.",
                           "REGISTRATIONS_DISABLED", 403)
        if not data.get("tos_accepted"):
            return _refuse("You must accept the Terms of Service to register.", "TOS_REQUIRED", 400)
        client_ip = _get_client_ip()
        ip_hash = _hash_identifier(client_ip) if client_ip else None
        raw_fp = data.get("device_fingerprint") if isinstance(data.get("device_fingerprint"), str) else ""
        device_hash = _hash_identifier(raw_fp) if raw_fp else None
        blocked = _ip_signup_block(ip_hash, device_hash)
        if blocked:
            return blocked
        name = (first + " " + (tg.get("last_name") or "")).strip()[:255] or f"User {tg_id}"
        now = datetime.utcnow()
        user = User(
            telegram_user_id=tg_id,
            telegram_username=username,
            telegram_first_name=first,
            telegram_connected_at=now,
            full_name=name,
            auth_provider="telegram",
            password_hash=None,
            referral_code=secrets.token_urlsafe(8)[:10],
            email_verified=False,
            signup_ip_hash=ip_hash,
            device_fingerprint_hash=device_hash,
            tos_version_accepted="2.0",
            tos_accepted_at=now,
            aup_accepted_at=now,
        )
        db.session.add(user)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            user = _find_user(tg_id)
            if user is None:
                return _refuse("Telegram sign-in did not complete. Try again.", "TELEGRAM_RETRY", 409)
        else:
            _finish_new_user(user, state.get("ref") or "", ip_hash, device_hash)
            created = True
    elif user.telegram_user_id == tg_id and (
            user.telegram_username != username or user.telegram_first_name != first):
        user.telegram_username = username
        user.telegram_first_name = first

    if user.is_banned:
        db.session.rollback()
        return _refuse(f"Account banned: {user.ban_reason or 'No reason provided'}", "BANNED", 403)
    if user.is_locked:
        db.session.rollback()
        return _refuse("Account temporarily locked due to too many failed attempts. Try again later.",
                       "ACCOUNT_LOCKED", 429)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        user = _find_user(tg_id)
        if user is None:
            return _refuse("Telegram sign-in did not complete. Try again.", "TELEGRAM_RETRY", 409)
        created = False
    if created:
        logger.info("Telegram website sign-up: new user %s", user.id)

    if user.totp_enabled and user.totp_secret and not _check_totp_trusted(user.id):
        return _totp_pending_response(user)
    return _issue_full_session(user, 201 if created else 200, {"created": created, "status": "approved"})
