from __future__ import annotations

import json
import unittest
from typing import TYPE_CHECKING
from unittest.mock import patch

from anti_fwd_spam.evidence import ReportStore
from anti_fwd_spam.moderation import Moderator
from tests.test_reviews import BOT_ID, CONFIG, NOW, Database, Response, Telegram

if TYPE_CHECKING:
    from tests.test_model import StreamingResponse

HANDLE = "drama_watch_bot"


class ChannelTelegram(Telegram):
    """Resolve one fictional channel handle and reject every other lookup."""

    async def __call__(
        self, url: str, *, method: str, headers: dict[str, str], body: str | None = None, **_: object
    ) -> StreamingResponse | Response:
        if url.rsplit("/", 1)[-1] == "getChat":
            assert body is not None
            self.calls.append(("getChat", json.loads(body)))
            if json.loads(body).get("chat_id") == f"@{HANDLE}":
                return Response({"ok": True, "result": {"id": -100999, "type": "channel", "username": HANDLE}})
            return Response({"ok": False, "error_code": 400, "description": "chat not found"}, 400)
        return await super().__call__(url, method=method, headers=headers, body=body)


def command_update(
    update_id: int, message_id: int, text: str, sender: int = 99, **sender_fields: object
) -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": sender, "is_bot": False, "first_name": "Member", **sender_fields},
            "text": text,
            "entities": [{"type": "bot_command", "offset": 0, "length": 3}],
        },
    }


def mention_update(update_id: int, message_id: int, **options: object) -> dict[str, object]:
    handle = str(options.get("handle", HANDLE))
    text = f"new episode tonight @{handle} watch now"
    entity = {"type": "mention", "offset": text.index("@"), "length": len(handle) + 1}
    message: dict[str, object] = {
        "message_id": message_id,
        "date": NOW,
        "chat": {"id": -100, "type": "supergroup"},
        "from": {"id": options.get("sender", 42), "is_bot": False, "first_name": "Member"},
    }
    if options.get("caption"):
        message["photo"] = [{"file_id": "photo-1"}]
        message["caption"] = text
        if options.get("entity", True):
            message["caption_entities"] = [entity]
    else:
        message["text"] = text
        if options.get("entity", True):
            message["entities"] = [entity]
    if options.get("reply") is not None:
        message["reply_to_message"] = options["reply"]
    return {"update_id": update_id, "message": message}


class MentionHandleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.store = ReportStore(self.database)
        self.telegram = ChannelTelegram()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", ())

    async def _deliver(self, update: dict[str, object]) -> int:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
            self.moderator.background = None
        return response.status

    async def _handles(self) -> list[str]:
        rows = await self.database.prepare("SELECT handle FROM blacklisted_mention_handles ORDER BY handle").all()
        return [row.handle for row in rows.results]

    async def test_listed_bs_registers_handle_and_source_idempotently(self) -> None:
        self.telegram.messages.update({96, 97})
        self.assertEqual(await self._deliver(command_update(700, 96, f"/bs @{HANDLE}")), 200)
        self.assertEqual(await self._deliver(command_update(701, 97, f"/bs @{HANDLE.upper()}")), 200)
        self.assertEqual(await self._handles(), [HANDLE])
        sent = [str(call["text"]) for call in self.telegram.calls_named("sendMessage")]
        self.assertTrue(any(f"Mention handle saved in D1: @{HANDLE}" in text for text in sent))
        sources = await self.database.prepare("SELECT source_id FROM blacklisted_sources").all()
        self.assertEqual([row.source_id for row in sources.results], [-100999])

    async def test_unresolvable_handle_still_registers(self) -> None:
        self.telegram.messages.add(96)
        self.assertEqual(await self._deliver(command_update(700, 96, "/bs @renamed_watch")), 200)
        self.assertEqual(await self._handles(), ["renamed_watch"])

    async def test_unresolvable_handle_reply_says_source_was_not_saved(self) -> None:
        self.telegram.messages.add(96)
        self.assertEqual(await self._deliver(command_update(700, 96, "/bs @renamed_watch")), 200)
        sent = [str(call["text"]) for call in self.telegram.calls_named("sendMessage")]
        self.assertEqual(
            sent,
            [
                (
                    "Mention handle saved in D1: @renamed_watch\n"
                    "Could not resolve the source; only the mention handle was saved."
                )
            ],
        )

    async def test_unlisted_bs_does_not_register(self) -> None:
        self.telegram.messages.add(96)
        self.assertEqual(await self._deliver(command_update(700, 96, f"/bs @{HANDLE}", sender=42)), 200)
        self.assertEqual(await self._handles(), [])

    async def test_invalid_and_protected_handles_do_not_register(self) -> None:
        self.telegram.messages.update({96, 97, 98, 99})
        self.assertEqual(await self._deliver(command_update(700, 96, "/bs @abc")), 200)
        self.assertEqual(await self._deliver(command_update(701, 97, "/bs @bad-handle")), 200)
        self.assertEqual(await self._deliver(command_update(702, 98, "/bs @test_bot")), 200)
        own = command_update(703, 99, f"/bs @{HANDLE}", username=HANDLE)
        self.assertEqual(await self._deliver(own), 200)
        self.assertEqual(await self._handles(), [])

    async def test_low_history_mention_is_deleted_and_muted(self) -> None:
        await self.store.add_mention_handle(BOT_ID, HANDLE, NOW)
        self.telegram.messages.add(97)
        self.assertEqual(await self._deliver(mention_update(710, 97)), 200)
        self.assertEqual(len(self.telegram.calls_named("deleteMessage")), 1)
        restricts = self.telegram.calls_named("restrictChatMember")
        self.assertEqual(len(restricts), 1)
        self.assertEqual(restricts[0]["user_id"], 42)

    async def test_caption_mention_matches_case_insensitively(self) -> None:
        await self.store.add_mention_handle(BOT_ID, HANDLE, NOW)
        self.telegram.messages.add(97)
        update = mention_update(710, 97, caption=True, handle="Drama_Watch_Bot")
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(len(self.telegram.calls_named("deleteMessage")), 1)
        self.assertEqual(len(self.telegram.calls_named("restrictChatMember")), 1)

    async def test_four_character_handle_blocks_external_reply_promotion(self) -> None:
        self.telegram.messages.update({96, 97})
        self.assertEqual(await self._deliver(command_update(700, 96, "/bs @nndj")), 200)
        self.assertEqual(await self._handles(), ["nndj"])
        update = mention_update(710, 97, caption=True, handle="nndj")
        message = update["message"]
        assert isinstance(message, dict)
        message["external_reply"] = {
            "origin": {
                "type": "channel",
                "chat": {"id": -100777, "type": "channel", "title": "Daily notes"},
                "message_id": 1,
                "date": NOW,
            },
        }
        self.assertEqual(await self._deliver(update), 200)
        deleted = [call["message_id"] for call in self.telegram.calls_named("deleteMessage")]
        self.assertIn(97, deleted)
        restricts = self.telegram.calls_named("restrictChatMember")
        self.assertEqual([call["user_id"] for call in restricts], [42])

    async def test_text_mention_of_listed_handle_is_deleted_and_muted(self) -> None:
        await self.store.add_mention_handle(BOT_ID, HANDLE, NOW)
        self.telegram.messages.add(97)
        update = mention_update(710, 97, entity=False)
        message = update["message"]
        assert isinstance(message, dict)
        message["entities"] = [
            {
                "type": "text_mention",
                "offset": 0,
                "length": 3,
                "user": {"id": 777, "is_bot": False, "first_name": "Drama", "username": HANDLE},
            }
        ]
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual([call["user_id"] for call in self.telegram.calls_named("restrictChatMember")], [42])

    async def test_unavailable_handle_list_leaves_message_for_retry(self) -> None:
        await self.database.prepare("DROP TABLE blacklisted_mention_handles").run()
        self.telegram.messages.add(97)
        self.assertEqual(await self._deliver(mention_update(710, 97)), 503)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.assertEqual(self.telegram.calls_named("restrictChatMember"), [])

    async def test_listed_reporter_mention_goes_to_model_instead_of_mute(self) -> None:
        await self.store.add_mention_handle(BOT_ID, HANDLE, NOW)
        self.telegram.messages.add(97)
        self.assertEqual(await self._deliver(mention_update(710, 97, sender=99)), 200)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.assertEqual(self.telegram.calls_named("restrictChatMember"), [])
        tasks = await self.database.prepare("SELECT message_id FROM model_tasks").all()
        self.assertEqual([row.message_id for row in tasks.results], [97])

    async def test_established_member_is_not_auto_muted(self) -> None:
        await self.store.add_mention_handle(BOT_ID, HANDLE, NOW)
        await (
            self.database.prepare(
                "INSERT INTO member_activity VALUES (?, -100, 42, 10)",
            )
            .bind(BOT_ID)
            .run()
        )
        self.telegram.messages.add(97)
        self.assertEqual(await self._deliver(mention_update(710, 97)), 200)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.assertEqual(self.telegram.calls_named("restrictChatMember"), [])

    async def test_plain_text_and_referenced_handles_do_not_match(self) -> None:
        await self.store.add_mention_handle(BOT_ID, HANDLE, NOW)
        self.telegram.messages.update({97, 98})
        self.assertEqual(await self._deliver(mention_update(710, 97, entity=False)), 200)
        reply = {
            "message_id": 80,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": 33, "is_bot": False, "first_name": "Spammer"},
            "text": f"watch @{HANDLE}",
            "entities": [{"type": "mention", "offset": 6, "length": len(HANDLE) + 1}],
        }
        update = mention_update(711, 98, handle="ordinary_member", reply=reply)
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.assertEqual(self.telegram.calls_named("restrictChatMember"), [])
