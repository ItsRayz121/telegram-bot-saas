"""Discord OAuth2 login for Guildizer (replaces Telegizer's Mini App initData auth).

Flow:
  GET  /auth/discord/login     -> redirect to Discord's authorize screen
  GET  /auth/discord/callback  -> exchange code, upsert user + guild memberships,
                                  set a signed session cookie, bounce to frontend
  GET  /auth/me                -> the logged-in user (or 401)
  POST /auth/logout            -> clear the session cookie

The session is a signed, timed token (itsdangerous) carrying just the user id,
stored in an httpOnly cookie. No server-side session store needed.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import urlencode

from flask import (
    Blueprint,
    current_app,
    g,
    jsonify,
    make_response,
    redirect,
    request,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

import account_link
import discord_api
from config import Config
from database import SessionLocal
from models import Guild, User, UserGuild

auth_bp = Blueprint("auth", __name__)

_OAUTH_SCOPES = "identify guilds"
_STATE_COOKIE = "guildizer_oauth_state"
_INTENT_COOKIE = "guildizer_oauth_intent"
SIGNIN_TICKET_SALT = "telegizer-discord-signin"   # same salt on the Telegizer side


# --- session token helpers ----------------------------------------------------
def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(Config.SECRET_KEY, salt="guildizer-session")


def _issue_session(user_id: int, epoch: int = 0, fresh_login: bool = False) -> str:
    """fresh_login marks a token minted by an actual Discord OAuth login (not by the
    sliding renewal). Only such a token, within LINK_WINDOW, may link a Telegizer
    account, so a stolen or old session can never be linked."""
    data = {"uid": str(user_id), "ep": int(epoch or 0)}
    if fresh_login:
        data["fl"] = 1
    return _serializer().dumps(data)


# How long after "Connect Discord" the page may link the Telegizer account.
LINK_WINDOW_SECONDS = 10 * 60


def _fresh_login_user_id() -> int | None:
    """The Discord user, only if this request's cookie comes from a Discord login made
    in the last LINK_WINDOW_SECONDS (and is still valid)."""
    token = request.cookies.get(Config.SESSION_COOKIE_NAME)
    if not token:
        return None
    try:
        data, _issued = _serializer().loads(token, max_age=LINK_WINDOW_SECONDS, return_timestamp=True)
    except (BadSignature, SignatureExpired, ValueError, TypeError):
        return None
    if not data.get("fl"):
        return None
    return _session_user_id()


def _read_session(token: str):
    """(user_id, epoch) from a valid token, else None. Tokens minted before epochs
    existed carry no 'ep' and count as epoch 0."""
    try:
        data = _serializer().loads(token, max_age=Config.SESSION_MAX_AGE)
        return int(data["uid"]), int(data.get("ep") or 0)
    except (BadSignature, SignatureExpired, KeyError, ValueError, TypeError):
        return None


def _token_age_seconds(token: str) -> float | None:
    try:
        _, issued = _serializer().loads(token, max_age=Config.SESSION_MAX_AGE, return_timestamp=True)
    except (BadSignature, SignatureExpired, ValueError, TypeError):
        return None
    return (datetime.now(timezone.utc) - issued).total_seconds()


# Sliding session: a cookie older than this is re-issued on the next successful
# request, so someone who uses the dashboard never hits the hard 14-day expiry
# (which used to make every Discord server "disappear" behind "Connect Discord").
SESSION_RENEW_AFTER = 24 * 3600


@auth_bp.after_app_request
def _renew_session_cookie(resp):
    token = request.cookies.get(Config.SESSION_COOKIE_NAME)
    if not token or resp.status_code >= 400:
        return resp
    # The response already sets or clears the cookie (login, logout): leave it alone.
    if any(h.startswith(Config.SESSION_COOKIE_NAME + "=") for h in resp.headers.getlist("Set-Cookie")):
        return resp
    age = _token_age_seconds(token)
    if age is None or age < SESSION_RENEW_AFTER:
        return resp
    try:
        uid = _session_user_id()         # the cookie's own user; re-checks signature + epoch
        if uid is not None:
            _set_session_cookie(resp, uid)
    except Exception:  # noqa: BLE001 - renewal is best-effort; never fail the request
        current_app.logger.warning("Session renewal failed", exc_info=True)
    return resp


def _user_epoch(user_id: int) -> int | None:
    db = SessionLocal()
    try:
        u = db.get(User, user_id)
        return None if u is None else int(u.session_epoch or 0)
    finally:
        db.close()
        SessionLocal.remove()


def _set_session_cookie(resp, user_id: int, fresh_login: bool = False) -> None:
    resp.set_cookie(
        Config.SESSION_COOKIE_NAME,
        _issue_session(user_id, _user_epoch(user_id) or 0, fresh_login=fresh_login),
        max_age=Config.SESSION_MAX_AGE,
        httponly=True,
        secure=Config.SESSION_COOKIE_SECURE,
        samesite=Config.SESSION_COOKIE_SAMESITE,
    )


def _clear_session_cookie(resp) -> None:
    resp.delete_cookie(
        Config.SESSION_COOKIE_NAME,
        samesite=Config.SESSION_COOKIE_SAMESITE,
        secure=Config.SESSION_COOKIE_SECURE,
    )


# --- request-scoped current user ----------------------------------------------
def _bearer_token() -> str | None:
    """Session token from `Authorization: Bearer`, used by the Discord Activity,
    whose iframe can't rely on our cookie. Same token format as the cookie."""
    header = request.headers.get("Authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    return None


def current_user_id() -> int | None:
    """The Discord user behind this request.

    A Telegizer login linked to a Discord account comes first (account_link): it
    survives logout, cleared cookies and new browsers, and on a shared computer it
    wins over someone else's leftover Discord cookie. Otherwise the Discord session
    (cookie on the website, Bearer in the Activity).
    """
    linked = _linked_user_id()
    if linked is not None:
        return linked
    return _session_user_id()


def _linked_user_id() -> int | None:
    if not request.headers.get(account_link.TOKEN_HEADER):
        return None
    db = SessionLocal()
    try:
        return account_link.linked_discord_id(db)
    except Exception:  # noqa: BLE001 - fall back to the Discord session
        current_app.logger.warning("Linked-account lookup failed", exc_info=True)
        return None
    finally:
        db.close()
        SessionLocal.remove()


def _session_user_id() -> int | None:
    """The Discord session only (cookie or Bearer), ignoring any Telegizer link."""
    token = request.cookies.get(Config.SESSION_COOKIE_NAME) or _bearer_token()
    if not token:
        return None
    parsed = _read_session(token)
    if parsed is None:
        return None
    uid, epoch = parsed
    try:
        current = _user_epoch(uid)
    except Exception:  # noqa: BLE001 - fail closed: can't prove the session is still valid
        return None
    return uid if current is not None and current == epoch else None


def login_required(fn):
    """Guards an endpoint; sets g.user_id and g.db (a session) for the handler."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        uid = current_user_id()
        if uid is None:
            return jsonify(error="unauthorized"), 401
        g.user_id = uid
        g.db = SessionLocal()
        try:
            return fn(*args, **kwargs)
        finally:
            g.db.close()
            SessionLocal.remove()

    return wrapper


# --- routes -------------------------------------------------------------------
def _authorize_redirect(scope: str, extra: dict | None = None, intent: str | None = None):
    """Redirect to Discord's consent screen with a CSRF state cookie."""
    if not Config.DISCORD_CLIENT_ID:
        return jsonify(error="DISCORD_CLIENT_ID not configured"), 500
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": Config.DISCORD_CLIENT_ID,
        "redirect_uri": Config.DISCORD_REDIRECT_URI,
        "response_type": "code",
        "scope": scope,
        "state": state,
        **(extra or {}),
    }
    url = f"{discord_api.AUTHORIZE_URL}?{urlencode(params)}"
    resp = make_response(redirect(url))
    # short-lived CSRF state cookie
    resp.set_cookie(
        _STATE_COOKIE,
        state,
        max_age=600,
        httponly=True,
        secure=Config.SESSION_COOKIE_SECURE,
        samesite=Config.SESSION_COOKIE_SAMESITE,
    )
    if intent:
        resp.set_cookie(_INTENT_COOKIE, intent, max_age=600, httponly=True,
                        secure=Config.SESSION_COOKIE_SECURE, samesite=Config.SESSION_COOKIE_SAMESITE)
    else:
        resp.delete_cookie(_INTENT_COOKIE, samesite=Config.SESSION_COOKIE_SAMESITE,
                           secure=Config.SESSION_COOKIE_SECURE)
    return resp


def signin_available() -> bool:
    return bool(Config.BRIDGE_SECRET.strip())


def signin_url() -> str:
    """Where the bot's "Sign up with Discord" button and the website's button go."""
    return f"{Config.BACKEND_URL.rstrip('/')}/auth/discord/signin"


def make_signin_ticket(profile: dict, linked_tg: int | None) -> str:
    """Two-minute, single-use (enforced by Telegizer) proof of who just signed in with
    Discord. Carries a verified email only, and the Telegizer account this Discord
    account is already linked to, if any."""
    body = {
        "d": str(profile["id"]),
        "u": (profile.get("username") or "")[:64],
        "n": (profile.get("global_name") or "")[:64],
        "j": secrets.token_urlsafe(16),
    }
    email = profile.get("email")
    if email and profile.get("verified") is True:
        body["e"] = str(email)[:255]
    if linked_tg is not None:
        body["t"] = int(linked_tg)
    return URLSafeTimedSerializer(Config.BRIDGE_SECRET.strip(), salt=SIGNIN_TICKET_SALT).dumps(body)


@auth_bp.get("/auth/discord/signin")
def discord_signin():
    """"Continue with Discord" on telegizer.com (and "Sign up with Discord" in the bot's
    DMs): sign in with Discord, then into the Telegizer account (made if needed)."""
    if not signin_available() or not account_link.signin_flag_on():
        return redirect(f"{Config.FRONTEND_URL.rstrip('/')}/login?error=discord_signin_off")
    return _authorize_redirect(f"{_OAUTH_SCOPES} email", None, intent="signin")


@auth_bp.post("/auth/discord/confirm")
def discord_signin_confirm():
    """The page calls this before using a sign-in ticket: the ticket must belong to the
    Discord account that just signed in IN THIS BROWSER (its fresh session cookie).
    Otherwise someone could send a victim their own ticket, and the page would link the
    victim's freshly signed-in Discord account to the sender's Telegizer account."""
    if not signin_available():
        return jsonify(error="not_found"), 404
    body = request.get_json(silent=True) or {}
    ticket = body.get("ticket") if isinstance(body, dict) else None
    if not isinstance(ticket, str) or not ticket or len(ticket) > 2048:
        return jsonify(error="missing_ticket"), 400
    try:
        claims = URLSafeTimedSerializer(Config.BRIDGE_SECRET.strip(), salt=SIGNIN_TICKET_SALT).loads(ticket, max_age=300)
    except (BadSignature, SignatureExpired):
        return jsonify(error="invalid_ticket"), 401
    session_uid = _fresh_login_user_id()
    if session_uid is None or str(session_uid) != str((claims or {}).get("d")):
        return jsonify(error="other_browser"), 403
    return jsonify(ok=True)


@auth_bp.get("/auth/discord/login")
def discord_login():
    return _authorize_redirect(_OAUTH_SCOPES, {"prompt": "consent"})


@auth_bp.get("/auth/discord/add")
def discord_add():
    """One click "Add Guildizer": a single Discord screen signs the user in AND adds the
    bot (scopes identify+guilds+bot). The callback then lands on that server's
    dashboard. ?guild_id= preselects a server (from a server's own "Add" button).
    Administrator is asked for by default (on top of the normal set, like Dyno), so the
    bot works in every channel with nothing to set up. ?access=limited asks for the
    normal set only. GUILDIZER_FULL_ACCESS_INVITE_ENABLED=0 makes every link limited."""
    full = (request.args.get("access") or "").strip().lower() != "limited"
    extra = {"permissions": str(discord_api.bot_invite_permissions(full=full))}
    gid = (request.args.get("guild_id") or "").strip()
    if gid.isdigit() and len(gid) <= 20:
        extra.update(guild_id=gid, disable_guild_select="true")
    return _authorize_redirect(f"{_OAUTH_SCOPES} bot applications.commands", extra)


@auth_bp.get("/auth/discord/appeal/<int:guild_id>")
def discord_appeal_login(guild_id: int):
    """Sign-in for the ban appeal page: asks Discord only who the person is. It makes no
    account and no session (appeals.make_token)."""
    return _authorize_redirect("identify", None, intent=f"appeal-{guild_id}")


def _appeal_callback(guild_id: str):
    import appeals
    page = f"{Config.FRONTEND_URL.rstrip('/')}/appeal/{guild_id}"
    state, expected = request.args.get("state"), request.cookies.get(_STATE_COOKIE)
    code = request.args.get("code")
    if request.args.get("error"):
        target = f"{page}?error=cancelled"
    elif not code or not state or not expected or not secrets.compare_digest(state.encode(), expected.encode()):
        target = f"{page}?error=invalid_state"
    else:
        try:
            who = discord_api.get_current_user(discord_api.exchange_code(code)["access_token"])
            # After "#", so the token never reaches a server log or a Referer header.
            target = f"{page}#t={appeals.make_token(int(who['id']), who.get('username') or '', int(guild_id))}"
        except Exception:  # noqa: BLE001
            current_app.logger.exception("Appeal sign-in failed")
            target = f"{page}?error=oauth_failed"
    resp = make_response(redirect(target))
    for name in (_STATE_COOKIE, _INTENT_COOKIE):
        resp.delete_cookie(name, samesite=Config.SESSION_COOKIE_SAMESITE, secure=Config.SESSION_COOKIE_SECURE)
    return resp


@auth_bp.get("/auth/discord/callback")
def discord_callback():
    intent = request.cookies.get(_INTENT_COOKIE) or ""
    if intent.startswith("appeal-") and intent[7:].isdigit():
        return _appeal_callback(intent[7:])
    # Guildizer is a section inside telegizer.com → always return to that path.
    return_to = f"{Config.FRONTEND_URL}{Config.GUILDIZER_FRONTEND_PATH}"
    if request.cookies.get(_INTENT_COOKIE) == "signin":
        # Failures of "Continue with Discord" go back to the sign-in page.
        return_to = f"{Config.FRONTEND_URL.rstrip('/')}/login"

    error = request.args.get("error")
    if error:
        return redirect(f"{return_to}?{urlencode({'error': error[:64]})}")

    code = request.args.get("code")
    state = request.args.get("state")
    expected_state = request.cookies.get(_STATE_COOKIE)
    if not code or not state or not expected_state or not secrets.compare_digest(state.encode(), expected_state.encode()):
        return redirect(f"{return_to}?error=invalid_state")

    try:
        token = discord_api.exchange_code(code)
        access_token = token["access_token"]
        profile = discord_api.get_current_user(access_token)
        guilds = discord_api.get_user_guilds(access_token)
    except Exception:  # noqa: BLE001 — surface any OAuth/REST failure as a clean bounce
        current_app.logger.exception("Discord OAuth callback failed")
        return redirect(f"{return_to}?error=oauth_failed")

    user_id = _record_login(profile, guilds, token.get("refresh_token"))
    if request.cookies.get(_INTENT_COOKIE) == "signin":
        if not signin_available():
            return redirect(f"{return_to}?error=discord_signin_off")
        db = SessionLocal()
        try:
            linked_tg = account_link.linked_for_discord(db, user_id)
        finally:
            db.close()
            SessionLocal.remove()
        ticket = make_signin_ticket(profile, linked_tg)
        resp = make_response(redirect(f"{Config.FRONTEND_URL.rstrip('/')}/auth/discord?{urlencode({'ticket': ticket})}"))
        _set_session_cookie(resp, user_id, fresh_login=True)
        for name in (_STATE_COOKIE, _INTENT_COOKIE):
            resp.delete_cookie(name, samesite=Config.SESSION_COOKIE_SAMESITE, secure=Config.SESSION_COOKIE_SECURE)
        return resp
    # ?connected=1 tells the page this is a fresh Discord login, the one moment it may
    # link the Discord account to the signed-in Telegizer account.
    # After "Add Guildizer" Discord reports the server the bot was added to (in the token
    # response, and as ?guild_id=): land straight on that server's dashboard.
    added = str(((token.get("guild") or {}).get("id")) or request.args.get("guild_id") or "")
    if added.isdigit() and len(added) <= 20:
        resp = make_response(redirect(f"{return_to}/servers/{added}?connected=1&added=1"))
    else:
        resp = make_response(redirect(f"{return_to}?connected=1"))
    _set_session_cookie(resp, user_id, fresh_login=True)
    # Match the attributes the cookie was set with, or some browsers keep it.
    resp.delete_cookie(_STATE_COOKIE, samesite=Config.SESSION_COOKIE_SAMESITE,
                       secure=Config.SESSION_COOKIE_SECURE)
    return resp


def _record_login(profile: dict, guilds: list[dict], refresh: str | None = None) -> int:
    """Upsert the user and their guild memberships after a Discord login. Returns the user id.
    `refresh` (Discord refresh token) is stored encrypted so the server list can be
    re-read later without another login (account_link)."""
    db = SessionLocal()
    try:
        user_id = int(profile["id"])
        user = db.get(User, user_id) or User(id=user_id)
        user.username = profile.get("username")
        user.global_name = profile.get("global_name")
        user.avatar = profile.get("avatar")
        # The access token is used in-hand and never stored. The refresh token is
        # stored ENCRYPTED: it lets the server list be re-read so a linked Telegizer
        # account never has to reconnect, and so lost permissions are noticed.
        user.access_token = None
        user.token_expires_at = None
        if refresh:
            account_link.store_refresh_token(user, refresh)
        user.guilds_synced_at = datetime.utcnow()
        user.last_login_at = datetime.utcnow()
        db.add(user)

        _sync_memberships(db, user_id, guilds)
        db.commit()
        return user_id
    finally:
        db.close()
        SessionLocal.remove()


@auth_bp.post("/auth/activity/token")
def activity_token():
    """Login from inside Discord (the dashboard running as a Discord Activity).

    The Activity calls the Embedded App SDK's `authorize` and posts the code here.
    We exchange it, record the login exactly like the website callback, and return
    the session token as JSON instead of a cookie: the Activity keeps it in memory
    and sends `Authorization: Bearer <session>`. The Discord access token is
    returned once so the Activity can call the SDK's `authenticate`; it is never
    stored. Kill switch: GUILDIZER_ACTIVITY_ENABLED=0 makes this a 404.
    """
    if not Config.activity_enabled():
        return jsonify(error="not_found"), 404
    code = ((request.get_json(silent=True) or {}).get("code") or "").strip()
    if not code or len(code) > 512:
        return jsonify(error="missing_code"), 400
    try:
        # The SDK's authorize sends no redirect_uri, so the exchange must not either.
        token = discord_api.exchange_code(code, redirect_uri=None)
        access_token = token["access_token"]
        profile = discord_api.get_current_user(access_token)
        guilds = discord_api.get_user_guilds(access_token)
    except Exception:  # noqa: BLE001 - any OAuth/REST failure is the same answer to the client
        current_app.logger.exception("Discord Activity token exchange failed")
        return jsonify(error="oauth_failed"), 502

    user_id = _record_login(profile, guilds, token.get("refresh_token"))
    return jsonify(
        session=_issue_session(user_id, _user_epoch(user_id) or 0),
        access_token=access_token,
        user={"id": str(user_id), "username": profile.get("username"),
              "global_name": profile.get("global_name"), "avatar": profile.get("avatar")},
    )


def _sync_memberships(db, user_id: int, guilds: list[dict]) -> None:
    """Upsert the user's guild list into Guild + UserGuild rows.

    We only ever *create* guild stubs here (name/icon) — bot_present is left for
    the bot's gateway sync to set. Stale memberships (left servers) are removed.
    """
    seen: set[int] = set()
    for gd in guilds:
        gid = int(gd["id"])
        seen.add(gid)
        permissions = int(gd.get("permissions", 0) or 0)
        is_owner = bool(gd.get("owner"))

        guild = db.get(Guild, gid)
        if guild is None:
            guild = Guild(id=gid, bot_present=False)
            db.add(guild)
        guild.name = gd.get("name")
        guild.icon = gd.get("icon")
        if is_owner and guild.owner_id is None:
            guild.owner_id = user_id

        membership = db.get(UserGuild, {"user_id": user_id, "guild_id": gid})
        if membership is None:
            membership = UserGuild(user_id=user_id, guild_id=gid)
            db.add(membership)
        membership.permissions = str(permissions)
        membership.is_owner = is_owner
        membership.can_manage = discord_api.can_manage(permissions, is_owner=is_owner)
        membership.updated_at = datetime.utcnow()

    # Drop memberships the user no longer has. A successful reply is authoritative,
    # even an empty one: keeping rows would let someone who lost Manage Server keep
    # managing that server. Failed Discord calls raise before reaching here.
    stale = (
        db.query(UserGuild)
        .filter(UserGuild.user_id == user_id, ~UserGuild.guild_id.in_(seen or {0}))
        .all()
    )
    for m in stale:
        db.delete(m)


@auth_bp.get("/auth/me")
def me():
    uid = current_user_id()
    # Telegizer email super-admin bridge: a platform owner reaches the Guildizer
    # admin panel via their website login (no Discord session). The admin gate
    # (admin_required) already honors this token; /auth/me must too, otherwise the
    # admin layout's access check 401s and shows "access required" despite the
    # bridge being valid. Only consulted when there's no native Discord session.
    if uid is None:
        from admin import bridge_super_admin, BRIDGE_ADMIN_ID
        ident = bridge_super_admin()
        if ident is not None:
            return jsonify(
                id=BRIDGE_ADMIN_ID,
                email=ident.get("email"),
                username=ident.get("email") or "Telegizer Admin",
                is_bridge_admin=True,
                is_admin=True,
                admin_role="super",
            )
        # No Discord session and the bridge didn't authorise. Tell the client
        # enough to explain *why* so the admin gate isn't a silent dead end.
        from config import Config
        had_token = bool(request.headers.get("X-Telegizer-Token"))
        return jsonify(
            error="unauthorized",
            bridge_configured=bool(Config.TELEGIZER_API_URL),
            had_token=had_token,
        ), 401
    db = SessionLocal()
    try:
        user = db.get(User, uid)
        if user is None:
            return jsonify(error="unauthorized"), 401
        # Keep the unified-plan stamp fresh on every dashboard load (not only the
        # Custom bots page), so a paid Telegizer owner never looks lapsed to the
        # custom-bot lifecycle. Cheap: skips the remote lookup when stamped today.
        try:
            import custom_bot_lifecycle
            custom_bot_lifecycle.refresh_unified_pro(db, uid)
        except Exception:  # noqa: BLE001
            db.rollback()
        user = db.get(User, uid)
        data = user.to_dict()
        data["telegizer_linked"] = user.telegizer_user_id is not None
        from admin import is_admin as _is_admin, is_super as _is_super  # env super-admins + DB roles
        data["is_admin"] = _is_admin(uid)
        data["admin_role"] = "super" if _is_super(uid) else ("support" if _is_admin(uid) else None)
        return jsonify(data)
    finally:
        db.close()
        SessionLocal.remove()


@auth_bp.post("/auth/signout")
def signout():
    """Sign out of THIS browser only: clear the cookie. Called on every Telegizer
    logout, so the next person on a shared computer never sees these servers. The
    Telegizer link stays, so logging back in to Telegizer restores the servers."""
    resp = make_response(jsonify(ok=True))
    _clear_session_cookie(resp)
    return resp


@auth_bp.post("/auth/logout")
def logout():
    """Log out everywhere: clear the cookie AND revoke every session token issued so
    far (bumps the user's epoch), so a copied cookie stops working too. This also
    ends the Telegizer link (account_link checks the epoch it was made at)."""
    uid = current_user_id()
    if uid is not None:
        db = SessionLocal()
        try:
            u = db.get(User, uid)
            if u is not None:
                u.session_epoch = int(u.session_epoch or 0) + 1
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        finally:
            db.close()
            SessionLocal.remove()
    resp = make_response(jsonify(ok=True))
    _clear_session_cookie(resp)
    return resp


# --- Telegizer account link (account_link.py) ----------------------------------
@auth_bp.post("/auth/telegizer/link")
def telegizer_link():
    """Attach the signed-in Discord account to the signed-in Telegizer account.

    Needs BOTH logins in this request: the Discord session (cookie, or Bearer) and
    a valid X-Telegizer-Token. The page calls it right after a fresh "Connect
    Discord". From then on the Telegizer login alone brings the servers back.
    """
    if not account_link.enabled():
        return jsonify(error="not_found"), 404
    if _session_user_id() is None:
        return jsonify(error="unauthorized"), 401
    # Only right after a real "Connect Discord": a stolen, old or renewed session
    # must never be able to attach this Discord account to someone's Telegizer login.
    discord_id = _fresh_login_user_id()
    if discord_id is None:
        return jsonify(error="fresh_discord_login_required"), 403
    tg_id = account_link.telegizer_user_id()
    if tg_id is None:
        return jsonify(error="telegizer_login_required"), 400
    db = SessionLocal()
    try:
        account_link.link(db, discord_id, tg_id)
        # Once per Discord account: the bot DMs "add Guildizer to your first server" (dm_outbox).
        import dm_outbox
        dm_outbox.queue_first_server(db, discord_id)
        db.commit()
    finally:
        db.close()
        SessionLocal.remove()
    return jsonify(linked=True)


def _servers_by_account(db, user_ids, limit=50):
    """Servers with Guildizer in them that each Discord account can manage (Settings
    shows them under the account). Same source as the server list: the account's
    Discord server list, saved at sign-in."""
    if not user_ids:
        return {}
    rows = (db.query(UserGuild.user_id, Guild.id, Guild.name, Guild.custom_bot_id)
            .join(Guild, Guild.id == UserGuild.guild_id)
            .filter(UserGuild.user_id.in_(user_ids), UserGuild.can_manage.is_(True),
                    Guild.bot_present.is_(True))
            .order_by(Guild.name)
            .all())
    out = {}
    for uid, gid, name, custom_bot_id in rows:
        lst = out.setdefault(uid, [])
        if len(lst) < limit:
            lst.append({"id": str(gid), "name": name or str(gid), "custom_bot": custom_bot_id is not None})
    return out


@auth_bp.get("/auth/telegizer/accounts")
def telegizer_accounts():
    """The Discord accounts linked to the signed-in Telegizer account (Settings and
    the Discord page's account switcher). `current` is the one this request uses."""
    if not account_link.enabled():
        return jsonify(accounts=[], multi=False)
    tg_id = account_link.telegizer_user_id()
    if tg_id is None:
        return jsonify(error="telegizer_login_required"), 401
    db = SessionLocal()
    try:
        current = account_link.linked_discord_id(db)
        users = account_link.linked_users(db, tg_id)
        servers = _servers_by_account(db, [u.id for u in users])
        accounts = [{**u.to_dict(), "current": u.id == current, "servers": servers.get(u.id, [])}
                    for u in users]
    finally:
        db.close()
        SessionLocal.remove()
    return jsonify(accounts=accounts, multi=account_link.multi_enabled())


@auth_bp.post("/auth/telegizer/primary")
def telegizer_primary():
    """Make one linked Discord account the primary: the one every browser opens with
    unless it picked another. Primary = the newest link, so this just re-dates it."""
    if not account_link.enabled():
        return jsonify(error="not_found"), 404
    tg_id = account_link.telegizer_user_id()
    if tg_id is None:
        return jsonify(error="telegizer_login_required"), 401
    raw = str((request.get_json(silent=True) or {}).get("id") or "")
    if not raw.isdigit() or len(raw) > 20:
        return jsonify(error="bad_id"), 400
    db = SessionLocal()
    try:
        user = next((u for u in account_link.linked_users(db, tg_id) if u.id == int(raw)), None)
        if user is None:
            return jsonify(error="not_linked"), 404
        user.telegizer_linked_at = account_link.newest_stamp(db, user.telegizer_user_id)
        db.commit()
    finally:
        db.close()
        SessionLocal.remove()
    return jsonify(primary=raw)


@auth_bp.post("/auth/telegizer/unlink")
def telegizer_unlink():
    """Disconnect Discord from the Telegizer account (servers need "Connect Discord" again)."""
    uid = current_user_id()
    if uid is None:
        return jsonify(error="unauthorized"), 401
    body = request.get_json(silent=True) or {}
    import bot_sharing
    db = SessionLocal()
    try:
        ids = {uid}
        if body.get("all") is True:          # account deletion: every linked Discord account
            tg = account_link.telegizer_user_id()
            if tg is not None:
                ids |= {u.id for u in account_link.linked_users(db, tg)}
        for did in ids:
            account_link.unlink(db, did)
            u = db.get(User, did)
            if u is not None:
                account_link.store_refresh_token(u, None)
                u.session_epoch = int(u.session_epoch or 0) + 1      # end Discord sessions too
                # We can't check their servers any more: whole-bot shares they gave pause until
                # they connect Discord again.
                u.guilds_synced_at = None
            if body.get("all") is True:      # the account is going away: end the shares for good
                bot_sharing.forget_user(db, did)
        db.commit()
    finally:
        db.close()
        SessionLocal.remove()
    resp = make_response(jsonify(linked=False))
    _clear_session_cookie(resp)
    return resp
