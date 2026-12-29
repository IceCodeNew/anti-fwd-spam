"""Compose replies for the /moo easter egg, which never affects moderation.

A tribute to `apt moo`: more moos summon another cow. The cows here are drawn for this bot.
"""

# ruff: noqa: RUF001 - Chinese replies use full-width punctuation.

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

MOO_COMMANDS = ("/moo", "/moow")
MOO_WORDS = frozenset({"moo", "moow"})
MOO_COOLDOWN_SECONDS = 30
NEW_YEAR_DAYS = 3
MOO_TIMEZONE_OFFSET = timedelta(hours=8)

# Telegram trims leading whitespace, so every cow's first line starts at column zero.
# ASCII only: entity lengths count UTF-16 units, and wide characters break the alignment.
UNIMPRESSED_COW = r"""
\\__     __//
  \ \___/ /
 ~(  - -  )~
  |  ___  |
  | (o o) |
   \_____/
""".strip("\n")
SUPER_COW = r"""
~~___________   (\_/)
 ~~\  NIUQU  \__(- -)
  ~~\___________(o_o)
      //    //
""".strip("\n")
SLEEPING_COW = r"""
(\_/)  z z Z
(- -)_________
(o_o)         \*
   (__________)
wWwwWwWwwwWWwwWwW
""".strip("\n")
COWS = (UNIMPRESSED_COW, SUPER_COW, SLEEPING_COW)

MOO_LINES = (
    "Have you mooed today? 今天你哞了吗？",
    "哞～",
    "哞……（看什么看，没见过牛上班？）",
    "哞？又要我去？",
    "牛去！哞！",
)
NEW_YEAR_LINES = (
    "新年快乐，哞～",
    "哞！新的一年，广告退散！",
    "元旦还在加班的牛：哞……",
)

# Kept per Worker isolate: losing it only costs an extra moo, so it needs no D1 write.
_last_moo: dict[int, int] = {}


def count_moos(argument: str | None) -> int:
    """Count the command and its repeated moos; anything else after the command counts as none."""
    if argument is None:
        return 0
    words = argument.casefold().split()
    return 1 + len(words) if MOO_WORDS.issuperset(words) else 0


def pick_cow(moos: int) -> str:
    """Give each count its own cow, and any larger count a random one."""
    return COWS[moos - 1] if moos <= len(COWS) else secrets.choice(COWS)


def pick_line(sent_at: int) -> str:
    """Choose a line, using the New Year set on January 1-3 in UTC+8."""
    today = datetime.fromtimestamp(sent_at, UTC) + MOO_TIMEZONE_OFFSET
    new_year = today.month == 1 and today.day <= NEW_YEAR_DAYS
    return secrets.choice(NEW_YEAR_LINES if new_year else MOO_LINES)


def claim_moo(chat_id: int, now: int) -> bool:
    """Allow one moo per chat and cooldown, dropping expired entries."""
    for expired in [chat for chat, last in _last_moo.items() if now - last >= MOO_COOLDOWN_SECONDS]:
        del _last_moo[expired]
    if chat_id in _last_moo:
        return False
    _last_moo[chat_id] = now
    return True
