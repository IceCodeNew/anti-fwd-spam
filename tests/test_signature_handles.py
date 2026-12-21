from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from anti_fwd_spam.evidence import ReportStore
from anti_fwd_spam.moderation import Moderator
from tests.test_mention_handles import ChannelTelegram, command_update
from tests.test_reviews import BOT_ID, CONFIG, NOW, Database

PROMOTED = "wsdfsrdgfdezsdbot"


def signature_update(update_id: int, message_id: int, text: str, *, sender: int = 42) -> dict[str, object]:
    """Build a group message whose every @handle carries a Telegram mention entity."""
    entities = []
    start = text.find("@")
    while start != -1:
        end = start + 1
        while end < len(text) and (text[end].isascii() and (text[end].isalnum() or text[end] == "_")):
            end += 1
        entities.append({"type": "mention", "offset": start, "length": end - start})
        start = text.find("@", end)
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": sender, "is_bot": False, "first_name": "Yure"},
            "text": text,
            "entities": entities,
        },
    }


class SignatureHandleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.telegram = ChannelTelegram()
        self.moderator = Moderator(CONFIG, self.telegram, ReportStore(self.database), "test_bot", ())

    async def _deliver(self, update: dict[str, object]) -> int:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
            self.moderator.background = None
        return response.status

    async def _origins(self) -> dict[str, str]:
        rows = await self.database.prepare("SELECT handle, origin FROM blacklisted_mention_handles").all()
        return {row.handle: row.origin for row in rows.results}

    async def test_campaign_marker_blacklists_its_handle_for_later_messages(self) -> None:
        self.telegram.messages.update({97, 98})
        marker = f"@{PROMOTED} campaign_001 g17978074337429570988e"
        self.assertEqual(await self._deliver(signature_update(710, 97, marker)), 200)
        self.assertEqual(await self._origins(), {PROMOTED: "signature"})
        follow_up = signature_update(711, 98, f"new drama tonight @{PROMOTED}", sender=43)
        self.assertEqual(await self._deliver(follow_up), 200)
        self.assertEqual([call["message_id"] for call in self.telegram.calls_named("deleteMessage")], [97, 98])
        self.assertEqual([call["user_id"] for call in self.telegram.calls_named("restrictChatMember")], [42, 43])

    async def test_start_payload_blacklists_every_named_bot(self) -> None:
        self.telegram.messages.add(97)
        update = signature_update(710, 97, "/start 501 @example_one_bot @Example_Two_Bot")
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(await self._origins(), {"example_one_bot": "signature", "example_two_bot": "signature"})

    async def test_handle_without_mention_entity_is_not_blacklisted(self) -> None:
        self.telegram.messages.add(97)
        update = signature_update(710, 97, f"@{PROMOTED} campaign_001")
        message = update["message"]
        assert isinstance(message, dict)
        message["entities"] = []
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual([call["message_id"] for call in self.telegram.calls_named("deleteMessage")], [97])
        self.assertEqual(await self._origins(), {})

    async def test_handle_outside_the_signature_is_not_blacklisted(self) -> None:
        self.telegram.messages.add(97)
        update = signature_update(710, 97, f"@{PROMOTED} campaign_001 ask @group_admin_team")
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(await self._origins(), {PROMOTED: "signature"})

    async def test_unmoderated_signatures_add_nothing(self) -> None:
        marker = f"@{PROMOTED} campaign_001"
        self.telegram.messages.update({96, 97})
        await self.database.prepare("INSERT INTO member_activity VALUES (?, -100, 44, 10)").bind(BOT_ID).run()
        self.assertEqual(await self._deliver(signature_update(710, 96, marker, sender=44)), 200)
        self.telegram.status = "administrator"
        self.assertEqual(await self._deliver(signature_update(711, 97, marker, sender=45)), 200)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.assertEqual(await self._origins(), {})

    async def test_listed_reporter_signature_adds_nothing(self) -> None:
        self.telegram.messages.add(97)
        self.assertEqual(await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001", sender=99)), 200)
        self.assertEqual([call["message_id"] for call in self.telegram.calls_named("deleteMessage")], [97])
        self.assertEqual(await self._origins(), {})

    async def test_message_already_deleted_by_its_author_adds_nothing(self) -> None:
        self.assertEqual(await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001")), 200)
        self.assertEqual([call["message_id"] for call in self.telegram.calls_named("deleteMessage")], [97])
        self.assertEqual(await self._origins(), {})

    async def test_registered_handle_keeps_command_origin(self) -> None:
        self.telegram.messages.update({96, 97})
        self.assertEqual(await self._deliver(command_update(700, 96, f"/bs @{PROMOTED}")), 200)
        self.assertEqual(await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001")), 200)
        self.assertEqual(await self._origins(), {PROMOTED: "command"})

    async def test_unavailable_storage_keeps_the_moderation(self) -> None:
        await self.database.prepare("DROP TABLE blacklisted_mention_handles").run()
        await self.database.prepare(
            "CREATE TABLE blacklisted_mention_handles (bot_id INTEGER, handle TEXT, added_at INTEGER)"
        ).run()
        self.telegram.messages.add(97)
        with self.assertLogs("anti_fwd_spam.moderation", "WARNING"):
            status = await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001"))
        self.assertEqual(status, 200)
        self.assertEqual([call["message_id"] for call in self.telegram.calls_named("deleteMessage")], [97])
        self.assertEqual([call["user_id"] for call in self.telegram.calls_named("restrictChatMember")], [42])
