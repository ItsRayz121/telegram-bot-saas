"""Global slash-command sync that keeps the Activity entry point command.

When an app has an Activity, Discord gives it one global PRIMARY_ENTRY_POINT
command (type 4, the "Launch" button in the App Launcher). discord.py 2.4 does
not know that command type, so `tree.sync()` bulk-overwrites the global list
without it, and Discord rejects that overwrite. Because the official bot syncs in
setup_hook, a rejected sync would stop the bot from booting the moment
Activities are switched on in the Developer Portal.

`sync_global` reads the live global list first and carries the entry point
command into the overwrite. With no entry point present it sends exactly what
`tree.sync()` would.
"""
from __future__ import annotations

import logging

log = logging.getLogger("guildizer.command_sync")

PRIMARY_ENTRY_POINT = 4
# Fields Discord accepts back on a bulk overwrite. version/application_id are
# server-owned and omitted.
_KEEP = ("id", "name", "type", "handler", "description", "integration_types",
         "contexts", "name_localizations", "description_localizations",
         "default_member_permissions", "nsfw")


def merge_entry_point(local: list[dict], remote: list[dict]) -> list[dict]:
    """`local` plus every remote entry point command not already in `local`."""
    names = {c.get("name") for c in local}
    out = list(local)
    for cmd in remote or []:
        if cmd.get("type") == PRIMARY_ENTRY_POINT and cmd.get("name") not in names:
            out.append({k: cmd[k] for k in _KEEP if k in cmd})
    return out


async def _tree_payload(tree) -> list[dict]:
    """The list `CommandTree.sync()` would send for the global scope."""
    commands = tree._get_all_commands(guild=None)
    translator = tree.translator
    if translator:
        return [await c.get_translated_payload(tree, translator) for c in commands]
    return [c.to_dict(tree) for c in commands]


def _remember(client, commands) -> None:
    """Keep the command ids so posts can show clickable </name:id> mentions."""
    try:
        import mentions
        mentions.remember_commands(getattr(client, "custom_bot_id", None) or 0, commands)
    except Exception:  # noqa: BLE001 - mentions are cosmetic, never block a boot
        log.debug("could not remember command ids", exc_info=True)


async def sync_global(client) -> int:
    """Overwrite the global command list, keeping the entry point. Returns the count."""
    app_id = client.application_id
    try:
        remote = await client.http.get_global_commands(app_id)
    except Exception:  # noqa: BLE001 - can't read: behave exactly as before
        log.warning("Could not read global commands; falling back to tree.sync()", exc_info=True)
        synced = await client.tree.sync()
        _remember(client, synced)
        return len(synced)
    payload = merge_entry_point(await _tree_payload(client.tree), remote)
    data = await client.http.bulk_upsert_global_commands(app_id, payload=payload)
    _remember(client, data)
    kept = len(payload) - len(client.tree._get_all_commands(guild=None))
    if kept:
        log.info("Kept %d Activity entry point command(s) in the global sync.", kept)
    return len(data)
