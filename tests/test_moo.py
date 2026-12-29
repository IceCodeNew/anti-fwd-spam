from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from anti_fwd_spam import moo
from anti_fwd_spam.evidence import ReportStore
from anti_fwd_spam.moderation import Moderator
from anti_fwd_spam.telegram import TelegramError
from tests.test_moderation_guards import StatusTelegram
from tests.test_reviews import BOT_ID, CONFIG, NOW, Database

CHAT = -100


def moo_update(text: str = "/moo", message_id: int = 90, **fields: object) -> dict[str, object]:
    return {
        "update_id": message_id,
        "message": {
            "message_id": message_id,
            "date": NOW,
            "chat": {"id": CHAT, "type": "supergroup"},
            "from": {"id": 42, "is_bot": False, "first_name": "Member"},
            "text": text,
            "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split(maxsplit=1)[0])}],
            **fields,
        },
    }


class MooTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        moo._last_moo.clear()  # noqa: SLF001 - Isolate the per-process cooldown between scenarios.
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.store = ReportStore(self.database)
        self.telegram = StatusTelegram()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", ())

    async def dispatch(self, update: dict[str, object]) -> int:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
            self.moderator.background = None
        return response.status

    def moos(self) -> list[dict[str, object]]:
        return self.telegram.calls_named("sendMessage")

    async def test_user_any_member_gets_a_moo(self) -> None:
        """user: Given an ordinary member, When they send a moo command, Then the bot replies and keeps it."""
        for index, text in enumerate(("/moo", "/moow", "/MOO", "/moo@test_bot")):
            with self.subTest(text=text):
                moo._last_moo.clear()  # noqa: SLF001 - Each spelling starts outside the cooldown.
                self.assertEqual(await self.dispatch(moo_update(text, 90 + index)), 200)
                self.assertEqual(len(self.moos()), index + 1)
                self.assertTrue(str(self.moos()[-1]["text"]).endswith(moo.MOO_LINES))
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])

    async def test_user_more_moos_summon_another_cow(self) -> None:
        """user: Given one to three moos, When the command arrives, Then each count shows its own monospace cow."""
        scenes = (("/moo", "- -  )~"), ("/moo moo", "NIUQU"), ("/moow MOO moow", "z z Z"))
        for index, (text, feature) in enumerate(scenes):
            with self.subTest(text=text):
                moo._last_moo.clear()  # noqa: SLF001 - Each count starts outside the cooldown.
                await self.dispatch(moo_update(text, 90 + index))
                reply = self.moos()[-1]
                cow, _, line = str(reply["text"]).rpartition("\n")
                self.assertIn(feature, cow)
                self.assertIn(line, moo.MOO_LINES)
                self.assertEqual(reply["entities"], [{"type": "pre", "offset": 0, "length": len(cow)}])
        moo._last_moo.clear()  # noqa: SLF001 - The larger count also starts outside the cooldown.
        await self.dispatch(moo_update("/moo" + " moo" * 9, 99))
        self.assertIn(str(self.moos()[-1]["text"]).rpartition("\n")[0], moo.COWS)

    def test_user_cows_survive_telegram_formatting(self) -> None:
        """user: Given Telegram trims leading spaces, When a cow is sent, Then its first line still lines up."""
        for cow in moo.COWS:
            with self.subTest(cow=cow):
                self.assertTrue(cow.isascii())
                self.assertFalse(cow[0].isspace())

    async def test_user_other_messages_stay_silent(self) -> None:
        """user: Given text that is not only a moo for this bot, When it arrives, Then the bot does not moo."""
        updates = (
            moo_update("/moo hello", 90),
            moo_update("/moo moo https://example.com", 98),
            moo_update("/moo@other_bot", 91),
            moo_update("/moose", 92),
            moo_update("moo", 93, entities=[]),
            moo_update("/moo", 94, chat={"id": 42, "type": "private"}),
            moo_update("/moo", 95, **{"from": {"id": 43, "is_bot": True, "first_name": "Bot"}}),
            moo_update("/moo", 89, sender_chat={"id": CHAT, "type": "supergroup", "title": "Group"}),
            moo_update("/moo", 96, forward_origin={"type": "hidden_user", "sender_user_name": "x", "date": NOW}),
        )
        for update in updates:
            with self.subTest(update=update):
                await self.dispatch(update)
        self.assertEqual(self.moos(), [])

    async def test_user_editing_a_reply_into_a_moo_stays_silent(self) -> None:
        """user: Given an edited reply, which is classified again, When it becomes /moo, Then the bot does not moo."""
        target = {
            "message_id": 80,
            "date": NOW,
            "chat": {"id": CHAT, "type": "supergroup"},
            "from": {"id": 43, "is_bot": False, "first_name": "Friend"},
            "text": "hello",
        }
        edited = moo_update("/moo", 97, reply_to_message=target)
        edited["edited_message"] = edited.pop("message")
        await self.dispatch(edited)
        self.assertEqual(self.moos(), [])
        await self.dispatch(moo_update("/moo", 98, reply_to_message=target))
        self.assertEqual(len(self.moos()), 1)

    async def test_user_each_group_has_its_own_cooldown(self) -> None:
        """user: Given a recent moo in one group, When another group sends /moo, Then the bot moos there too."""
        await self.dispatch(moo_update(message_id=90))
        await self.dispatch(moo_update(message_id=91, chat={"id": -200, "type": "supergroup"}))
        self.assertEqual([moo["chat_id"] for moo in self.moos()], [CHAT, -200])

    async def test_user_cooldown_and_redelivery_prevent_repeats(self) -> None:
        """user: Given a recent moo, When commands repeat or are redelivered, Then the bot moos once per cooldown."""
        await self.dispatch(moo_update(message_id=90))
        await self.dispatch(moo_update(message_id=91))
        self.assertEqual(len(self.moos()), 1)
        self.now.return_value = NOW + moo.MOO_COOLDOWN_SECONDS
        await self.dispatch(moo_update(message_id=90))
        self.assertEqual(len(self.moos()), 1)
        await self.dispatch(moo_update(message_id=92))
        self.assertEqual(len(self.moos()), 2)

    async def test_user_blacklisted_account_cannot_hide_behind_a_moo(self) -> None:
        """user: Given a blacklisted account, When it sends /moo, Then moderation runs and the bot does not moo."""
        await (
            self.database.prepare("INSERT INTO blacklisted_users (bot_id, user_id, added_at) VALUES (?, 42, ?)")
            .bind(BOT_ID, NOW)
            .run()
        )
        await self.dispatch(moo_update())
        self.assertEqual(self.moos(), [])
        self.assertTrue(self.telegram.calls_named("banChatMember"))

    async def test_user_failed_reply_does_not_fail_the_webhook(self) -> None:
        """user: Given Telegram rejects the reply, When /moo arrives, Then the update still completes."""
        with patch.object(self.moderator, "_reply_text", side_effect=TelegramError(retryable=True)) as reply:
            self.assertEqual(await self.dispatch(moo_update()), 200)
        reply.assert_awaited_once()

    def test_user_new_year_lines_follow_utc8(self) -> None:
        """user: Given January 1-3 in UTC+8, When a line is chosen, Then it comes from the New Year set."""
        cases = (
            (datetime(2026, 12, 31, 15, 59, 59, tzinfo=UTC), moo.MOO_LINES),
            (datetime(2026, 12, 31, 16, 0, tzinfo=UTC), moo.NEW_YEAR_LINES),
            (datetime(2027, 1, 3, 15, 59, 59, tzinfo=UTC), moo.NEW_YEAR_LINES),
            (datetime(2027, 1, 3, 16, 0, tzinfo=UTC), moo.MOO_LINES),
        )
        for moment, lines in cases:
            with self.subTest(moment=moment):
                self.assertIn(moo.pick_line(int(moment.timestamp())), lines)
