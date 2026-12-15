"""Thin Discord REST client for Guildizer. Self-contained — no Telegizer imports.

Covers exactly what Phase 1 needs:
  - OAuth2 token exchange / refresh
  - fetch the logged-in user and their guild list (user token)
  - fetch a guild's channels / roles (bot token) as a REST fallback to the
    bot's gateway sync
"""
from __future__ import annotations

import requests

from config import Config

API_BASE = "https://discord.com/api/v10"
# User-facing OAuth2 consent screen (login + bot invite). Distinct from API_BASE,
# which is the REST endpoint used for token exchange and bot calls.
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
_TIMEOUT = 15


# --- Permission bit constants we care about (Discord permission bitfield) -----
PERM_MANAGE_GUILD = 1 << 5          # 32 — "Manage Server"
PERM_ADMINISTRATOR = 1 << 3         # 8

# Bot-invite permission set: enough to manage roles/channels, moderate, and
# post. Deliberately NOT Administrator. Override with DISCORD_BOT_PERMISSIONS.
_INVITE_BITS = (
    (1 << 0)   # Create Instant Invite
    | (1 << 1)   # Kick Members
    | (1 << 2)   # Ban Members
    | (1 << 4)   # Manage Channels
    | (1 << 5)   # Manage Guild
    | (1 << 6)   # Add Reactions
    | (1 << 7)   # View Audit Log (anti-nuke)
    | (1 << 10)  # View Channels
    | (1 << 11)  # Send Messages
    | (1 << 13)  # Manage Messages
    | (1 << 14)  # Embed Links
    | (1 << 15)  # Attach Files
    | (1 << 16)  # Read Message History
    | (1 << 20)  # Connect (Discord needs it to rename a live-counter channel)
    | (1 << 27)  # Manage Nicknames
    | (1 << 28)  # Manage Roles
    | (1 << 29)  # Manage Webhooks
    | (1 << 40)  # Moderate Members (timeout)
)


def bot_invite_permissions(full: bool = False) -> int:
    """The permissions the add screen asks for. full=True adds Administrator on top of the
    normal set, so an owner who unticks Administrator still gets every limited permission."""
    if full and Config.full_access_invite_enabled():
        return bot_invite_permissions() | PERM_ADMINISTRATOR
    raw = Config.DISCORD_BOT_PERMISSIONS
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return _INVITE_BITS


def can_manage(permissions: int, *, is_owner: bool) -> bool:
    """True if the user owns the guild or has Manage Server / Administrator."""
    return (
        is_owner
        or bool(permissions & PERM_ADMINISTRATOR)
        or bool(permissions & PERM_MANAGE_GUILD)
    )


# --- OAuth2 -------------------------------------------------------------------
_DEFAULT_REDIRECT = object()


def exchange_code(code: str, redirect_uri=_DEFAULT_REDIRECT) -> dict:
    """Exchange an authorization code for an access/refresh token pair.

    The website login sends the configured redirect URI. A code from the Activity
    SDK's `authorize` was issued without one, so pass redirect_uri=None to omit it.
    """
    data = {
        "client_id": Config.DISCORD_CLIENT_ID,
        "client_secret": Config.DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
    }
    if redirect_uri is _DEFAULT_REDIRECT:
        redirect_uri = Config.DISCORD_REDIRECT_URI
    if redirect_uri is not None:
        data["redirect_uri"] = redirect_uri
    resp = requests.post(
        f"{API_BASE}/oauth2/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


def refresh_token(refresh: str) -> dict:
    data = {
        "client_id": Config.DISCORD_CLIENT_ID,
        "client_secret": Config.DISCORD_CLIENT_SECRET,
        "grant_type": "refresh_token",
        "refresh_token": refresh,
    }
    resp = requests.post(
        f"{API_BASE}/oauth2/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


# --- User token calls ---------------------------------------------------------
def get_current_user(access_token: str) -> dict:
    resp = requests.get(
        f"{API_BASE}/users/@me",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()




# --- Bot token calls (REST fallback to gateway sync) --------------------------
def _bot_headers(token: str | None = None) -> dict:
    """Official bot token by default; pass a custom bot's token for guilds it serves."""
    return {"Authorization": f"Bot {token or Config.DISCORD_BOT_TOKEN}"}


def get_guild_channels(guild_id: int, token: str | None = None) -> list[dict]:
    resp = requests.get(
        f"{API_BASE}/guilds/{guild_id}/channels",
        headers=_bot_headers(token),
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


def get_guild_roles(guild_id: int, token: str | None = None) -> list[dict]:
    resp = requests.get(
        f"{API_BASE}/guilds/{guild_id}/roles",
        headers=_bot_headers(token),
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


def get_guild_counts(guild_id: int, token: str | None = None) -> dict:
    """Guild object with approximate member counts (name/icon/counts)."""
    resp = requests.get(
        f"{API_BASE}/guilds/{guild_id}",
        params={"with_counts": "true"},
        headers=_bot_headers(token),
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


def avatar_url(user: dict, size: int = 64) -> str:
    """CDN URL of a Discord user's avatar (default avatar when none is set)."""
    uid = str(user.get("id") or "0")
    if user.get("avatar"):
        return f"https://cdn.discordapp.com/avatars/{uid}/{user['avatar']}.png?size={size}"
    idx = (int(uid) >> 22) % 6 if uid.isdigit() else 0
    return f"https://cdn.discordapp.com/embed/avatars/{idx}.png"


def list_guild_members(guild_id: int, token: str | None = None, max_pages: int = 10) -> tuple[list[dict], bool]:
    """(members, complete) - paginated REST member list, bounded to max_pages*1000.
    `complete` is False when the cap was hit, so callers can say "partial" instead of
    showing a count that silently undercounts. Needs the Server Members intent."""
    out: list[dict] = []
    after = "0"
    for _ in range(max_pages):
        resp = requests.get(
            f"{API_BASE}/guilds/{guild_id}/members",
            params={"limit": 1000, "after": after},
            headers=_bot_headers(token), timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        page = resp.json()
        out.extend(page)
        if len(page) < 1000:
            return out, True
        after = page[-1]["user"]["id"]
    return out, False


def list_guild_bots(guild_id: int, token: str | None = None, max_pages: int = 5) -> list[dict]:
    """Bot accounts that are members of the guild."""
    members, _ = list_guild_members(guild_id, token, max_pages)
    return [m["user"] for m in members if (m.get("user") or {}).get("bot")]


def get_user_guilds(access_token: str) -> list[dict]:
    """Every guild the user is in, including their `permissions` and `owner`.

    Discord returns at most 200 per call, so this pages with `after` until a short
    page. Without paging, anyone in more than 200 servers lost the rest from the
    dashboard on every login.
    """
    out: list[dict] = []
    after = None
    for _ in range(50):  # hard stop: 10,000 servers
        params = {"limit": 200}
        if after:
            params["after"] = after
        resp = requests.get(
            f"{API_BASE}/users/@me/guilds",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        page = resp.json()
        out.extend(page)
        if len(page) < 200:
            break
        after = page[-1]["id"]
    return out



def get_member(guild_id: int, user_id: int, token: str | None = None) -> dict | None:
    """The guild member object (roles, user), or None when they're not in the server."""
    resp = requests.get(f"{API_BASE}/guilds/{int(guild_id)}/members/{int(user_id)}",
                        headers=_bot_headers(token), timeout=_TIMEOUT)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def get_self_id(token: str | None = None) -> int:
    """Discord user id of the bot that owns `token`."""
    resp = requests.get(f"{API_BASE}/users/@me", headers=_bot_headers(token), timeout=_TIMEOUT)
    resp.raise_for_status()
    return int(resp.json()["id"])


def get_user(user_id: int, token: str | None = None) -> dict | None:
    """Public user object for any Discord id; None when it doesn't exist."""
    resp = requests.get(f"{API_BASE}/users/{int(user_id)}",
                        headers=_bot_headers(token), timeout=_TIMEOUT)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def create_role(guild_id: int, name: str, color: int = 0, token: str | None = None,
                reason: str | None = None, hoist: bool = False, mentionable: bool = False) -> dict:
    """Create a plain role: NO permissions, not hoisted, not mentionable. Returns the
    role object (id, name, color, position, permissions)."""
    h = _bot_headers(token)
    if reason:
        h["X-Audit-Log-Reason"] = reason[:400]
    resp = requests.post(
        f"{API_BASE}/guilds/{int(guild_id)}/roles", headers=h, timeout=_TIMEOUT,
        json={"name": name[:100], "color": max(0, min(0xFFFFFF, int(color))),
              "permissions": "0", "hoist": bool(hoist), "mentionable": bool(mentionable)},
    )
    resp.raise_for_status()
    return resp.json()


def set_member_role(guild_id: int, user_id: int, role_id: int, add: bool, token: str | None = None,
                    reason: str | None = None) -> None:
    """Give (add=True) or take (False) one role. Already-held / already-absent is fine."""
    h = _bot_headers(token)
    if reason:
        h["X-Audit-Log-Reason"] = reason[:400]
    url = f"{API_BASE}/guilds/{int(guild_id)}/members/{int(user_id)}/roles/{int(role_id)}"
    resp = requests.put(url, headers=h, timeout=_TIMEOUT) if add else requests.delete(url, headers=h, timeout=_TIMEOUT)
    resp.raise_for_status()


# --- Moderation via REST (dashboard row actions; no gateway needed) -----------
def _mod_headers(reason: str | None = None, token: str | None = None) -> dict:
    h = _bot_headers(token)
    if reason:
        h["X-Audit-Log-Reason"] = reason[:400]
    return h


def create_text_channel(guild_id: int, name: str, overwrites: list[dict], topic: str | None = None,
                        reason: str | None = None, token: str | None = None) -> dict:
    """Create a text channel with the given permission overwrites. Needs Manage Channels
    (and Manage Roles for the overwrites). Returns the channel object."""
    body = {"name": name, "type": 0, "permission_overwrites": overwrites}
    if topic:
        body["topic"] = topic[:1024]
    resp = requests.post(f"{API_BASE}/guilds/{int(guild_id)}/channels", json=body,
                         headers=_mod_headers(reason, token), timeout=_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def create_voice_channel(guild_id: int, name: str, overwrites: list[dict], token: str | None = None,
                         reason: str | None = None) -> dict:
    """Create a voice channel at the top of the list. Needs Manage Channels."""
    resp = requests.post(f"{API_BASE}/guilds/{int(guild_id)}/channels", headers=_mod_headers(reason, token),
                         json={"name": name[:100], "type": 2, "position": 0, "permission_overwrites": overwrites},
                         timeout=_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def rename_channel(channel_id: int, name: str, token: str | None = None) -> None:
    """Discord allows about two renames per channel every 10 minutes."""
    resp = requests.patch(f"{API_BASE}/channels/{int(channel_id)}", headers=_bot_headers(token),
                          json={"name": name[:100]}, timeout=_TIMEOUT)
    resp.raise_for_status()


def delete_channel(channel_id: int, token: str | None = None, reason: str | None = None) -> None:
    """Already deleted is fine."""
    resp = requests.delete(f"{API_BASE}/channels/{int(channel_id)}", headers=_mod_headers(reason, token),
                           timeout=_TIMEOUT)
    if resp.status_code != 404:
        resp.raise_for_status()


def set_channel_overwrite(channel_id: int, role_id: int, allow: int, deny: int, token: str | None = None,
                          reason: str | None = None) -> None:
    """Create or replace one role's permission overwrite on a channel. Needs Manage Roles
    (Manage Permissions) on that channel."""
    resp = requests.put(f"{API_BASE}/channels/{int(channel_id)}/permissions/{int(role_id)}",
                        headers=_mod_headers(reason, token),
                        json={"type": 0, "allow": str(int(allow)), "deny": str(int(deny))}, timeout=_TIMEOUT)
    resp.raise_for_status()


def delete_channel_overwrite(channel_id: int, role_id: int, token: str | None = None,
                             reason: str | None = None) -> None:
    """Remove one role's overwrite. Raises on 404 so the caller can tell a deleted channel."""
    resp = requests.delete(f"{API_BASE}/channels/{int(channel_id)}/permissions/{int(role_id)}",
                           headers=_mod_headers(reason, token), timeout=_TIMEOUT)
    resp.raise_for_status()


def get_role_member_counts(guild_id: int, token: str | None = None) -> dict:
    """{role id: members with it}, without @everyone."""
    resp = requests.get(f"{API_BASE}/guilds/{int(guild_id)}/roles/member-counts", headers=_bot_headers(token),
                        timeout=_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def get_self_id(token: str | None = None) -> int:
    """The user id of the bot this token belongs to."""
    resp = requests.get(f"{API_BASE}/users/@me", headers=_bot_headers(token), timeout=_TIMEOUT)
    resp.raise_for_status()
    return int(resp.json()["id"])


def kick_member(guild_id: int, user_id: int, reason: str | None = None, token: str | None = None) -> None:
    resp = requests.delete(
        f"{API_BASE}/guilds/{guild_id}/members/{user_id}",
        headers=_mod_headers(reason, token), timeout=_TIMEOUT,
    )
    resp.raise_for_status()


def ban_member(guild_id: int, user_id: int, reason: str | None = None,
               delete_message_seconds: int = 0, token: str | None = None) -> None:
    resp = requests.put(
        f"{API_BASE}/guilds/{guild_id}/bans/{user_id}",
        headers=_mod_headers(reason, token),
        json={"delete_message_seconds": max(0, min(604800, int(delete_message_seconds)))},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()


def timeout_member(guild_id: int, user_id: int, until_iso: str | None,
                   reason: str | None = None, token: str | None = None) -> None:
    """Set (or clear, when until_iso is None) a member's communication timeout."""
    resp = requests.patch(
        f"{API_BASE}/guilds/{guild_id}/members/{user_id}",
        headers=_mod_headers(reason, token),
        json={"communication_disabled_until": until_iso},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()


def get_ban(guild_id: int, user_id: int, token: str | None = None) -> dict | None:
    """The ban entry ({"reason", "user"}), or None when the person isn't banned."""
    resp = requests.get(f"{API_BASE}/guilds/{guild_id}/bans/{user_id}",
                        headers=_bot_headers(token), timeout=_TIMEOUT)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def post_message(channel_id: int, token: str | None, content: str, components: list | None = None,
                 ping_role: int | None = None, ping_users: list | None = None, embeds: list | None = None,
                 reply_to: int | None = None) -> dict:
    """One message that pings nobody, except ping_role and ping_users when given."""
    allowed = {"parse": []}
    if ping_role:
        allowed["roles"] = [str(ping_role)]
    if ping_users:
        allowed["users"] = [str(u) for u in ping_users]
    body = {"content": content[:1900], "allowed_mentions": allowed}
    if embeds:
        body["embeds"] = embeds
    if reply_to:
        body["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}
    if components:
        body["components"] = components
    resp = requests.post(f"{API_BASE}/channels/{channel_id}/messages", headers=_bot_headers(token),
                         json=body, timeout=_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def delete_message(channel_id: int, message_id: int, token: str | None) -> None:
    resp = requests.delete(f"{API_BASE}/channels/{channel_id}/messages/{message_id}", headers=_bot_headers(token),
                           timeout=_TIMEOUT)
    if resp.status_code != 404:
        resp.raise_for_status()


def edit_message(channel_id: int, message_id: int, token: str | None, body: dict) -> None:
    resp = requests.patch(f"{API_BASE}/channels/{channel_id}/messages/{message_id}", headers=_bot_headers(token),
                          json={"allowed_mentions": {"parse": []}, **body}, timeout=_TIMEOUT)
    resp.raise_for_status()


def send_dm(user_id: int, token: str | None, content: str, components: list | None = None) -> dict:
    resp = requests.post(f"{API_BASE}/users/@me/channels", headers=_bot_headers(token),
                         json={"recipient_id": str(user_id)}, timeout=_TIMEOUT)
    resp.raise_for_status()
    return post_message(int(resp.json()["id"]), token, content, components)


def unban_member(guild_id: int, user_id: int, reason: str | None = None, token: str | None = None) -> None:
    """Lift a ban. Treats an already-unbanned user (404) as success."""
    resp = requests.delete(
        f"{API_BASE}/guilds/{guild_id}/bans/{user_id}",
        headers=_mod_headers(reason, token), timeout=_TIMEOUT,
    )
    if resp.status_code == 404:
        return
    resp.raise_for_status()


def set_channel_slowmode(channel_id: int, seconds: int, reason: str | None = None,
                         token: str | None = None) -> None:
    """Set a text channel's native Slowmode (rate_limit_per_user). Discord allows
    0–21600s (0 disables). Needs the Manage Channels permission on the channel.
    `token` is the serving bot's token (custom bot) — official bot when omitted."""
    secs = max(0, min(21600, int(seconds)))
    h = _bot_headers(token)
    if reason:
        h["X-Audit-Log-Reason"] = reason[:400]
    resp = requests.patch(
        f"{API_BASE}/channels/{channel_id}",
        headers=h,
        json={"rate_limit_per_user": secs},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()


# --- White-label custom bot validation (arbitrary bot token) -------------------
# Application flags that report whether the privileged-intent toggles are ON in
# the app owner's Developer Portal. The *_LIMITED variants are what unverified
# apps (<100 servers) get — they are fully functional, so both bits count.
APP_FLAG_GATEWAY_GUILD_MEMBERS = 1 << 14
APP_FLAG_GATEWAY_GUILD_MEMBERS_LIMITED = 1 << 15
APP_FLAG_GATEWAY_MESSAGE_CONTENT = 1 << 18
APP_FLAG_GATEWAY_MESSAGE_CONTENT_LIMITED = 1 << 19


class InvalidBotToken(Exception):
    """The supplied token was rejected by Discord (401)."""


def _custom_bot_headers(token: str) -> dict:
    return {"Authorization": f"Bot {token}"}


def official_bot_in_guild(guild_id: int) -> bool | None:
    """Is the official Guildizer bot in this server? None when it can't be told."""
    try:
        r = requests.get(
            f"{API_BASE}/guilds/{int(guild_id)}",
            headers=_bot_headers(),
            timeout=_TIMEOUT,
        )
    except requests.RequestException:
        return None
    if r.status_code == 200:
        return True
    if r.status_code in (403, 404):
        return False
    return None


def leave_guilds(token: str, guild_ids) -> tuple[int, int]:
    """Make the bot behind `token` leave exactly the given servers.

    Best effort: returns (left, failed). Network errors count as failed rather
    than raising, so a disconnect/unlink is never blocked by Discord.
    """
    left = failed = 0
    for gid in guild_ids:
        try:
            r = requests.delete(
                f"{API_BASE}/users/@me/guilds/{int(gid)}",
                headers=_custom_bot_headers(token),
                timeout=_TIMEOUT,
            )
            if r.status_code in (200, 204):
                left += 1
            else:
                failed += 1
        except requests.RequestException:
            failed += 1
    return left, failed


def validate_bot_token(token: str) -> dict:
    """Validate a customer-supplied bot token and describe the bot behind it.

    Returns {bot_user_id, bot_username, bot_avatar, application_id,
             intents_members, intents_message_content}.
    Raises InvalidBotToken on a 401; lets network errors bubble for a 502.
    """
    me = requests.get(
        f"{API_BASE}/users/@me",
        headers=_custom_bot_headers(token),
        timeout=_TIMEOUT,
    )
    if me.status_code == 401:
        raise InvalidBotToken("Discord rejected this token.")
    me.raise_for_status()
    bot_user = me.json()

    app_resp = requests.get(
        f"{API_BASE}/oauth2/applications/@me",
        headers=_custom_bot_headers(token),
        timeout=_TIMEOUT,
    )
    if app_resp.status_code == 401:
        raise InvalidBotToken("Discord rejected this token.")
    app_resp.raise_for_status()
    app = app_resp.json()
    flags = int(app.get("flags") or 0)

    return {
        "bot_user_id": int(bot_user["id"]),
        "bot_username": bot_user.get("username"),
        "bot_avatar": bot_user.get("avatar"),
        "application_id": int(app["id"]),
        "intents_members": bool(
            flags & (APP_FLAG_GATEWAY_GUILD_MEMBERS | APP_FLAG_GATEWAY_GUILD_MEMBERS_LIMITED)
        ),
        "intents_message_content": bool(
            flags & (APP_FLAG_GATEWAY_MESSAGE_CONTENT | APP_FLAG_GATEWAY_MESSAGE_CONTENT_LIMITED)
        ),
        # "Requires OAuth2 Code Grant" ON makes a plain invite link fail.
        "require_code_grant": bool(app.get("bot_require_code_grant")),
    }
