"""Global command sync must keep Discord's Activity entry point command (type 4).
Run from discord-board/backend:  python -m pytest tests/test_command_sync.py
Discord is never contacted (the HTTP client is faked)."""
import asyncio
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
from discord import app_commands  # noqa: E402

import command_sync  # noqa: E402

LAUNCH = {"id": "9", "application_id": "1", "version": "5", "name": "launch",
          "description": "", "type": 4, "handler": 2,
          "integration_types": [0, 1], "contexts": [0, 1, 2]}


def test_entry_point_preserved():
    out = command_sync.merge_entry_point([{"name": "ping", "type": 1}], [LAUNCH])
    assert [c["name"] for c in out] == ["ping", "launch"]
    launch = out[1]
    assert launch["handler"] == 2 and launch["type"] == 4 and launch["id"] == "9"
    # server-owned read-only fields are not echoed back
    assert "version" not in launch and "application_id" not in launch


def test_no_entry_point_is_identity():
    local = [{"name": "ping", "type": 1}]
    remote = [{"id": "3", "name": "ping", "type": 1}, {"id": "4", "name": "old", "type": 1}]
    assert command_sync.merge_entry_point(local, remote) == local


def test_local_entry_point_wins():
    local = [{"name": "launch", "type": 4, "handler": 1}]
    out = command_sync.merge_entry_point(local, [LAUNCH])
    assert len(out) == 1 and out[0]["handler"] == 1


def _client(remote, *, fail_read=False):
    calls = {}

    class HTTP:
        async def get_global_commands(self, app_id):
            if fail_read:
                raise RuntimeError("discord down")
            return remote

        async def bulk_upsert_global_commands(self, app_id, payload):
            calls["payload"] = payload
            return payload

    client = discord.Client(intents=discord.Intents.none())
    client.http = HTTP()
    client._connection.application_id = 1
    tree = app_commands.CommandTree(client)

    @tree.command(name="ping", description="p")
    async def ping(interaction):  # pragma: no cover - never invoked
        pass

    async def fallback_sync(*a, **k):
        calls["fallback"] = True
        return []

    tree.sync = fallback_sync
    client.tree = tree
    return client, calls


def test_sync_global_sends_merged_payload():
    client, calls = _client([LAUNCH])
    n = asyncio.run(command_sync.sync_global(client))
    names = [c["name"] for c in calls["payload"]]
    assert names == ["ping", "launch"] and n == 2
    assert "fallback" not in calls


def test_sync_global_falls_back_when_read_fails():
    client, calls = _client([], fail_read=True)
    asyncio.run(command_sync.sync_global(client))
    assert calls.get("fallback") is True and "payload" not in calls
