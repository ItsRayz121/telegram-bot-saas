"""Continue with Discord, and the Guildizer bridge.

Guildizer (the Discord backend, its own service and database) runs the Discord OAuth
screen. When someone chose "Continue with Discord", Guildizer signs a ticket with
the shared GUILDIZER_BRIDGE_SECRET and sends the browser to /auth/discord?ticket=...
The page posts the ticket here, and we:

1. Verify it: signature, at most 2 minutes old, never used before.
2. Find the account: the Telegizer account Guildizer links this Discord account to
   (`t`, set only while that link exists), else an account that was MADE with
   Continue with Discord (`users.discord_user_id`, auth_provider "discord"). The
   Guildizer link is the only way into any other account, so disconnecting Discord
   really stops Discord sign-in from opening it.
3. Otherwise make one, the same way Google sign-up does: 14-day Pro trial, referral
   code, signup IP/device limits. A verified Discord email becomes the account email
   unless another account already uses it: then we refuse rather than merge, because
   Discord can't prove the person still owns that address.

The page then calls Guildizer's /auth/telegizer/link, so the Discord servers sit on
the account from the first visit.

Also here: GET /api/internal/guildizer/account, Guildizer's server-to-server call
for the bot's DM card (name and referral stats of a linked account). It needs the
same secret in X-Bridge-Secret.

Kill switches: admin flag `discord_signin_enabled` (button gone, POST refuses), or
unset GUILDIZER_BRIDGE_SECRET (sign-in and the internal calls are all off).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from datetime import datetime

from flask import Blueprint, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError

from ..config import Config
from ..middleware.rate_limit import rate_limit
from ..models import REFERRAL_MILESTONES, Referral, User, db

logger = logging.getLogger(__name__)

discord_signin_bp = Blueprint("discord_signin", __name__)

TICKET_SALT = "telegizer-discord-signin"
TICKET_MAX_AGE = 120
_used_local: dict[str, float] = {}
_used_lock = threading.Lock()


def _secret() -> str:
    return (getattr(Config, "GUILDIZER_BRIDGE_SECRET", "") or "").strip()


def discord_signin_available() -> bool:
    from .. import platform_config as pc
    return bool(_secret()) and pc.is_feature_enabled("discord_signin_enabled")


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_secret(), salt=TICKET_SALT)


def read_ticket(ticket: str) -> dict | None:
    """The ticket's claims, or None when forged, expired or malformed."""
    try:
        data = _serializer().loads(ticket, max_age=TICKET_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    did = str(data.get("d") or "")
    if not did.isdigit() or len(did) > 20 or not data.get("j"):
        return None
    return data


def claim_ticket(jti: str) -> bool:
    """True the first time a ticket id is seen (Redis across workers, else this process)."""
    key = "discord_ticket:" + hashlib.sha256(str(jti).encode()).hexdigest()
    try:
        from .auth import _get_redis
        r = _get_redis()
    except Exception:  # noqa: BLE001
        r = None
    if r is not None:
        try:
            return bool(r.set(key, "1", nx=True, ex=TICKET_MAX_AGE + 30))
        except Exception:  # noqa: BLE001 - fall through to the local set
            pass
    now = time.time()
    with _used_lock:
        for k, exp in list(_used_local.items()):
            if exp < now:
                _used_local.pop(k, None)
        if key in _used_local:
            return False
        _used_local[key] = now + TICKET_MAX_AGE + 30
        return True


def _refuse(message: str, code: str, status: int):
    return jsonify({"error": message, "code": code}), status


@discord_signin_bp.route("/api/auth/discord/config", methods=["GET"])
@rate_limit(requests_per_minute=60)
def discord_signin_config():
    """Public: whether to show "Continue with Discord"."""
    return jsonify({"enabled": discord_signin_available()})


@discord_signin_bp.route("/api/auth/discord", methods=["POST"])
@rate_limit(requests_per_minute=20)
def discord_signin():
    from .auth import (
        _approve_pending_referral, _check_totp_trusted, _finish_new_user, _get_client_ip,
        _hash_identifier, _ip_signup_block, _issue_full_session, _reward_referrer_async,
        _send_welcome_async, _totp_pending_response,
    )

    if not discord_signin_available():
        return _refuse("Discord sign-in is turned off right now. Use another way to sign in.",
                       "DISCORD_SIGNIN_DISABLED", 403)
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}

    def _s(key):
        v = data.get(key)
        return v.strip() if isinstance(v, str) else ""

    ticket = _s("ticket")
    if not ticket or len(ticket) > 2048:
        return _refuse("Missing Discord sign-in ticket.", "DISCORD_TICKET_MISSING", 400)
    claims = read_ticket(ticket)
    if claims is None:
        return _refuse("That Discord sign-in link has expired. Try Continue with Discord again.",
                       "DISCORD_TICKET_INVALID", 401)
    if not claim_ticket(claims["j"]):
        return _refuse("That Discord sign-in link was already used. Try Continue with Discord again.",
                       "DISCORD_TICKET_USED", 401)

    discord_id = str(claims["d"])
    linked = claims.get("t")
    user = None
    if linked is not None and str(linked).isdigit():
        user = db.session.get(User, int(linked))
    if user is None:
        user = User.query.filter_by(discord_user_id=discord_id, auth_provider="discord").first()

    created, referral = False, None
    if user is None:
        from .. import platform_config as pc
        if not pc.is_feature_enabled("registrations_enabled"):
            return _refuse("New registrations are temporarily disabled. Please check back later.",
                           "REGISTRATIONS_DISABLED", 403)
        # The sign-in and sign-up screens and the bot's card say "By continuing, you agree to..."
        if not data.get("tos_accepted"):
            return _refuse("You must accept the Terms of Service to register.", "TOS_REQUIRED", 400)
        email = (claims.get("e") or "").strip().lower()[:255] or None
        if email and User.query.filter_by(email=email).first():
            return _refuse(
                "An account with this Discord email already exists. Sign in with it, then "
                "connect Discord from Settings.", "DISCORD_EMAIL_EXISTS", 409)

        client_ip = _get_client_ip()
        ip_hash = _hash_identifier(client_ip) if client_ip else None
        raw_fp = _s("device_fingerprint")
        device_hash = _hash_identifier(raw_fp) if raw_fp else None
        blocked = _ip_signup_block(ip_hash, device_hash)
        if blocked:
            return blocked

        # The first release saved the Discord id on linked (email/Telegram) accounts too.
        # It opens nothing now (only "discord" accounts are looked up), so free it.
        User.query.filter(User.discord_user_id == discord_id, User.auth_provider != "discord").update(
            {User.discord_user_id: None}, synchronize_session=False)

        name = (claims.get("n") or claims.get("u") or "").strip()[:255] or f"Discord user {discord_id[-4:]}"
        now = datetime.utcnow()
        user = User(
            email=email,
            password_hash=None,
            full_name=name,
            auth_provider="discord",
            discord_user_id=discord_id,
            referral_code=secrets.token_urlsafe(8)[:10],
            email_verified=bool(email),   # Discord verified it (only verified emails are sent)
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
            # Double click / two tabs made it first, or the Discord id is already taken.
            db.session.rollback()
            user = User.query.filter_by(discord_user_id=discord_id, auth_provider="discord").first()
            if user is None:
                return _refuse("Discord sign-in did not complete. Try again.", "DISCORD_RETRY", 409)
        else:
            _finish_new_user(user, _s("ref"), ip_hash, device_hash)
            referral = _approve_pending_referral(user) if email else None
            created = True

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
        # Double click / two tabs: the other request made the account first.
        db.session.rollback()
        user = User.query.filter_by(discord_user_id=discord_id, auth_provider="discord").first()
        if user is None:
            return _refuse("Discord sign-in did not complete. Try again.", "DISCORD_RETRY", 409)
        created, referral = False, None
    _reward_referrer_async(user, referral)
    if created:
        if user.email:
            _send_welcome_async(user.email, user.full_name)
        logger.info("Discord sign-up: new user %s", user.id)

    if user.totp_enabled and user.totp_secret and not _check_totp_trusted(user.id):
        return _totp_pending_response(user)
    return _issue_full_session(user, 201 if created else 200, {"created": created})


# ── Guildizer → Telegizer, server to server ──────────────────────────────────
def _bridge_authorized() -> bool:
    secret = _secret()
    given = request.headers.get("X-Bridge-Secret", "")
    return bool(secret) and bool(given) and hmac.compare_digest(given.encode(), secret.encode())


@discord_signin_bp.route("/api/internal/guildizer/account", methods=["GET"])
@rate_limit(requests_per_minute=600)
def guildizer_account():
    """Name, plan and referral stats of a linked account, for the Discord bot's DM card."""
    if not _bridge_authorized():
        return jsonify({"error": "not_found"}), 404
    raw = (request.args.get("user_id") or "").strip()
    if not raw.isdigit():
        return jsonify({"error": "user_id required"}), 400
    user = db.session.get(User, int(raw))
    if user is None or user.is_banned:
        return jsonify({"error": "not_found"}), 404
    if not user.referral_code:
        user.get_or_create_referral_code()
        try:
            db.session.commit()
        except Exception:  # noqa: BLE001
            db.session.rollback()
    approved = Referral.query.filter_by(referrer_user_id=user.id, status="approved").count()
    total = Referral.query.filter_by(referrer_user_id=user.id).count()
    from .. import platform_config as pc
    milestones = [{"required": req, "reward_days": days, "reached": approved >= req}
                  for req, days in REFERRAL_MILESTONES]
    first = (user.full_name or "").split()[0] if user.full_name else ""
    return jsonify({
        "id": user.id,
        "first_name": first[:40],
        "plan": user.subscription_tier or "free",
        "referrals_enabled": pc.is_feature_enabled("referrals_enabled"),
        "referral_code": user.referral_code,
        "referral_link": f"{Config.FRONTEND_URL.rstrip('/')}/r/{user.referral_code}",
        "referrals_total": total,
        "referrals_approved": approved,
        "milestones": milestones,
    })
