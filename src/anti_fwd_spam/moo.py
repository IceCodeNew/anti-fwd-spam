"""Pick replies for the /moo easter egg, which never affects moderation."""

# ruff: noqa: RUF001 - Chinese replies use full-width punctuation.

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

MOO_COMMANDS = ("/moo", "/moow")
MOO_COOLDOWN_SECONDS = 30
NEW_YEAR_DAYS = 3
MOO_TIMEZONE_OFFSET = timedelta(hours=8)

MOO_REPLIES = (
    "哞～",
    "哞。",
    "哞……（看什么看，没见过牛上班？）",
    "哞？又要我去？",
    "牛去！哞！",
)
NEW_YEAR_REPLIES = (
    "新年快乐，哞～",
    "哞！新的一年，广告退散！",
    "元旦还在加班的牛：哞……",
)

# Kept per Worker isolate: losing it only costs an extra moo, so it needs no D1 write.
_last_moo: dict[int, int] = {}


def moo_reply(sent_at: int) -> str:
    """Choose a line, using the New Year set on January 1-3 in UTC+8."""
    today = datetime.fromtimestamp(sent_at, UTC) + MOO_TIMEZONE_OFFSET
    new_year = today.month == 1 and today.day <= NEW_YEAR_DAYS
    return secrets.choice(NEW_YEAR_REPLIES if new_year else MOO_REPLIES)


def claim_moo(chat_id: int, now: int) -> bool:
    """Allow one moo per chat and cooldown, dropping expired entries."""
    for expired in [chat for chat, last in _last_moo.items() if now - last >= MOO_COOLDOWN_SECONDS]:
        del _last_moo[expired]
    if chat_id in _last_moo:
        return False
    _last_moo[chat_id] = now
    return True
