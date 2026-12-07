"""Guildizer's copy of the shared retry rule (Telegizer: backend/retry_policy.py).

A scheduled job that fails is tried again 1, 5 and 15 minutes later, then it
stops and the failure is shown to the server's admins. Never forever: Discord
blocks a bot's IP for a while after 10,000 failed requests in 10 minutes.

discord.py already retries a single request up to 5 times on rate limits and
server errors; this rule is about the scheduler trying the whole job again.

Kill switch: RETRY_CAPS=off restores the old unlimited retries (no deploy).
"""
import os
from datetime import datetime

BACKOFF = (60, 300, 900)


def enabled() -> bool:
    return os.environ.get("RETRY_CAPS", "on").strip().lower() not in ("0", "off", "false", "no")


def max_attempts() -> int:
    try:
        return max(1, int(os.environ.get("RETRY_MAX_ATTEMPTS", "4")))
    except ValueError:
        return 4


def wait_seconds(attempts: int) -> int:
    if attempts <= 0:
        return 0
    return BACKOFF[min(attempts, len(BACKOFF)) - 1]


def due(attempts: int, last_attempt_at, now=None) -> bool:
    if not enabled() or not attempts or last_attempt_at is None:
        return True
    now = now or datetime.utcnow()
    return (now - last_attempt_at).total_seconds() >= wait_seconds(attempts)


def exhausted(attempts: int) -> bool:
    return enabled() and attempts >= max_attempts()
