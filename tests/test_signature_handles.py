from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import patch

from anti_fwd_spam.evidence import ReportStore
from anti_fwd_spam.model import ModelConfig
from anti_fwd_spam.moderation import Moderator
from tests.test_model import StreamingResponse
from tests.test_reviews import BOT_ID, CONFIG, NOW, Database, Response, Telegram

PROMOTED = "wsdfsrdgfdezsdbot"
CHAT = -100
OTHER_CHAT = -200
MODEL = ModelConfig("https://model.invalid/decisions", "test", "test-key")


class CampaignTelegram(Telegram):
    """Resolve fictional bot handles and report each bot's own membership in the group."""

    probability: float = 1

    def __init__(self) -> None:
        super().__init__()
        self.bots = {
            PROMOTED: 777,
            "example_one_bot": 778,
            "example_two_bot": 779,
            "group_helper_bot": 780,
            "test_bot": 781,
            "channel_news_bot": -1001,
            **{f"edge{index}_bot": 790 + index for index in range(4)},
        }
        self.bot_statuses = {777: "left", 778: "left", 779: "kicked", 780: "member", 781: "left"}
        self.bot_statuses.update({790 + index: "left" for index in range(4)})
        self.bot_statuses[-1001] = "left"
        self.failing: set[str] = set()

    async def __call__(
        self, url: str, *, method: str, headers: dict[str, str], body: str | None = None, **_: object
    ) -> StreamingResponse | Response:
        name = url.rsplit("/", 1)[-1]
        parameters = json.loads(body) if body is not None else {}
        bot_lookup = name == "getChat" or parameters.get("user_id") in self.bot_statuses
        if name in self.failing and bot_lookup:
            self.calls.append((name, parameters))
            return Response({"ok": False, "error_code": 500, "description": "Internal Server Error"}, 500)
        if name == "decisions":
            self.calls.append((name, parameters))
            payload = json.dumps(
                {"answers": [{"name": "spam", "type": "predicate", "probability": getattr(self, "probability", 1)}]}
            ).encode()

            async def read_body() -> bytes:
                return payload

            return StreamingResponse(read_body, asyncio.Event())
        if name == "getChat":
            self.calls.append((name, parameters))
            handle = str(parameters["chat_id"]).removeprefix("@").casefold()
            if handle not in self.bots:
                return Response({"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}, 400)
            identifier = self.bots[handle]
            account = {"id": identifier, "type": "private", "username": handle, "first_name": "Bot"}
            if identifier < 0:
                account = {"id": identifier, "type": "channel", "username": handle, "title": "News"}
            return Response({"ok": True, "result": account})
        if name == "getChatMember" and parameters.get("user_id") in self.bot_statuses:
            self.calls.append((name, parameters))
            status = self.bot_statuses[parameters["user_id"]]
            return Response({"ok": True, "result": {"status": status, "user": {"id": parameters["user_id"]}}})
        return await super().__call__(url, method=method, headers=headers, body=body)


def _entities(text: str) -> list[dict[str, object]]:
    """Mark every @handle as a mention entity, as Telegram does for typed usernames."""
    entities: list[dict[str, object]] = []
    start = text.find("@")
    while start != -1:
        end = start + 1
        while end < len(text) and text[end].isascii() and (text[end].isalnum() or text[end] == "_"):
            end += 1
        offset = len(text[:start].encode("utf-16-le")) // 2
        length = len(text[start:end].encode("utf-16-le")) // 2
        entities.append({"type": "mention", "offset": offset, "length": length})
        start = text.find("@", end)
    return entities


def signature_update(update_id: int, message_id: int, text: str, **options: object) -> dict[str, object]:
    message: dict[str, object] = {
        "message_id": message_id,
        "date": NOW,
        "chat": {"id": options.get("chat", CHAT), "type": "supergroup"},
        "from": {"id": options.get("sender", 42), "is_bot": options.get("is_bot", False), "first_name": "Yure"},
    }
    entities = _entities(text) if options.get("entities", True) else []
    if options.get("caption"):
        message.update(photo=[{"file_id": "photo-1"}], caption=text, caption_entities=entities)
    else:
        message.update(text=text, entities=entities)
    return {"update_id": update_id, "message": message}


class SignatureHandleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.telegram = CampaignTelegram()
        self.telegram.messages.update(range(96, 100))
        self.moderator = Moderator(CONFIG, self.telegram, ReportStore(self.database), "test_bot", ())

    async def _deliver(self, update: dict[str, object]) -> int:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
            self.moderator.background = None
        return response.status

    async def _recorded(self) -> list[tuple[int, str]]:
        rows = await self.database.prepare(
            "SELECT chat_id, handle FROM signature_mention_handles ORDER BY chat_id, handle"
        ).all()
        return [(row.chat_id, row.handle) for row in rows.results]

    def _deleted(self) -> list[object]:
        return [call["message_id"] for call in self.telegram.calls_named("deleteMessage")]

    async def test_campaign_marker_records_an_outside_bot_for_its_chat(self) -> None:
        self.moderator.models = (MODEL,)
        marker = f"@{PROMOTED} campaign_001 g17978074337429570988e"
        self.assertEqual(await self._deliver(signature_update(710, 97, marker)), 200)
        self.assertEqual(self.telegram.calls_named("decisions"), [])
        self.assertEqual(await self._recorded(), [(CHAT, PROMOTED)])

    async def test_recorded_handle_moderates_later_mentions_in_its_chat(self) -> None:
        await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001"))
        self.assertEqual(await self._deliver(signature_update(711, 98, f"drama tonight @{PROMOTED}", sender=43)), 200)
        self.assertEqual(self._deleted(), [97, 98])

    async def test_recorded_handle_does_not_reach_other_chats(self) -> None:
        await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001"))
        update = signature_update(711, 98, f"drama tonight @{PROMOTED}", sender=43, chat=OTHER_CHAT)
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(self._deleted(), [97])

    async def test_start_payload_records_each_outside_bot_but_never_this_bot(self) -> None:
        self.moderator.models = (MODEL,)
        update = signature_update(710, 97, "/start 501 @Example_One_Bot @example_two_bot @test_bot")
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(self.telegram.calls_named("decisions"), [])
        self.assertEqual(await self._recorded(), [(CHAT, "example_one_bot"), (CHAT, "example_two_bot")])

    async def test_four_candidates_are_all_recorded(self) -> None:
        bots = " ".join(f"@edge{index}_bot" for index in range(4))
        self.assertEqual(await self._deliver(signature_update(710, 97, f"/start 1 {bots}")), 200)
        self.assertEqual(await self._recorded(), [(CHAT, f"edge{index}_bot") for index in range(4)])

    async def test_channel_handle_is_not_recorded(self) -> None:
        self.assertEqual(await self._deliver(signature_update(710, 97, "@channel_news_bot campaign_1")), 200)
        self.assertEqual(await self._recorded(), [])

    async def test_too_many_candidates_record_nothing_without_lookups(self) -> None:
        bots = " ".join(f"@flood{index}_bot" for index in range(5))
        self.assertEqual(await self._deliver(signature_update(710, 97, f"/start 1 {bots}")), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(self.telegram.calls_named("getChat"), [])

    async def test_bot_in_this_chat_is_not_recorded(self) -> None:
        for offset, status in enumerate(("member", "restricted", "administrator")):
            with self.subTest(status=status):
                self.telegram.bot_statuses[780] = status
                await self._deliver(signature_update(710 + offset, 96 + offset, "@group_helper_bot campaign_1"))
                self.assertEqual(await self._recorded(), [])

    async def test_failed_lookup_records_nothing(self) -> None:
        for offset, method in enumerate(("getChat", "getChatMember")):
            with self.subTest(method=method):
                self.telegram.failing = {method}
                update = signature_update(710 + offset, 96 + offset, f"@{PROMOTED} campaign_001")
                self.assertEqual(await self._deliver(update), 200)
                self.assertEqual(await self._recorded(), [])

    async def test_text_mention_inside_signature_is_recorded(self) -> None:
        text = f"@{PROMOTED} campaign_001"
        update = signature_update(710, 97, text, entities=False)
        message = update["message"]
        assert isinstance(message, dict)
        account = {"id": 777, "is_bot": True, "first_name": "Bot", "username": PROMOTED}
        message["entities"] = [{"type": "text_mention", "offset": 0, "length": len(PROMOTED) + 1, "user": account}]
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(await self._recorded(), [(CHAT, PROMOTED)])

    async def test_bulk_ad_waits_for_model_and_keeps_message_when_not_spam(self) -> None:
        self.moderator.models = (MODEL,)
        self.telegram.probability = 0
        text = f"承接广*告*戴*發\uff0c十万精准各行业裙 包效果 包效果 @{PROMOTED}"
        self.assertEqual(await self._deliver(signature_update(710, 97, text)), 200)
        self.assertEqual(len(self.telegram.calls_named("decisions")), 1)
        self.assertEqual(self._deleted(), [])
        self.assertEqual(await self._recorded(), [])

    async def test_bulk_ad_without_model_leaves_message_visible(self) -> None:
        text = f"承接广*告*戴*發\uff0c十万精准各行业裙 包效果 包效果 @{PROMOTED}"
        self.assertEqual(await self._deliver(signature_update(710, 97, text)), 200)
        self.assertEqual(self.telegram.calls_named("decisions"), [])
        self.assertEqual(self._deleted(), [])
        self.assertEqual(await self._recorded(), [])

    async def test_bulk_ad_profile_match_still_requires_non_spam_model_result(self) -> None:
        self.moderator.models = (MODEL,)
        profile_calls = 0
        model_calls = 0

        async def profile_match(*_: object, **__: object) -> bool:
            nonlocal profile_calls
            profile_calls += 1
            return True

        async def spam_probability(*_: object, **__: object) -> float:
            nonlocal model_calls
            model_calls += 1
            return 0

        with (
            patch("anti_fwd_spam.tasks.ModelTasks._profile_match", new=profile_match),
            patch("anti_fwd_spam.tasks.spam_probability", new=spam_probability),
        ):
            text = f"承接广*告*戴*發\uff0c十万精准各行业裙 包效果 包效果 @{PROMOTED}"
            self.assertEqual(await self._deliver(signature_update(710, 97, text)), 200)

        self.assertEqual(profile_calls, 1)
        self.assertEqual(model_calls, 1)
        self.assertEqual(self.telegram.calls_named("decisions"), [])
        self.assertEqual(self._deleted(), [])
        self.assertEqual(await self._recorded(), [])

    async def test_bulk_ad_model_spam_records_only_after_deletion(self) -> None:
        self.moderator.models = (MODEL,)
        text = f"承接广*告*戴*發\uff0c十万精准各行业裙 包效果 包效果 @{PROMOTED}"
        self.assertEqual(await self._deliver(signature_update(710, 97, text)), 200)
        self.assertEqual(len(self.telegram.calls_named("decisions")), 1)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(await self._recorded(), [(CHAT, PROMOTED)])

    async def test_bulk_ad_model_deletion_failure_does_not_record(self) -> None:
        self.moderator.models = (MODEL,)
        self.telegram.faults.add("deleteMessage")
        text = f"承接广*告*戴*發\uff0c十万精准各行业裙 包效果 包效果 @{PROMOTED}"
        self.assertEqual(await self._deliver(signature_update(710, 97, text)), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertIn(97, self.telegram.messages)
        self.assertEqual(await self._recorded(), [])

    async def test_handle_without_bot_suffix_is_not_recorded(self) -> None:
        self.assertEqual(await self._deliver(signature_update(710, 97, "@group_admin campaign_1")), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(self.telegram.calls_named("getChat"), [])
        self.assertEqual(await self._recorded(), [])

    async def test_unresolvable_bot_handle_is_not_recorded(self) -> None:
        self.assertEqual(await self._deliver(signature_update(710, 97, "@vanished_promo_bot campaign_1")), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(await self._recorded(), [])

    async def test_handle_without_mention_entity_is_not_recorded(self) -> None:
        update = signature_update(710, 97, f"@{PROMOTED} campaign_001", entities=False)
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(await self._recorded(), [])

    async def test_handle_outside_the_signature_is_not_recorded(self) -> None:
        update = signature_update(710, 97, f"@{PROMOTED} campaign_001 ask @example_one_bot")
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(await self._recorded(), [(CHAT, PROMOTED)])

    async def test_plain_handle_inside_signature_is_not_recorded(self) -> None:
        text = f"@{PROMOTED} campaign_001 also @{PROMOTED}"
        update = signature_update(710, 97, text)
        message = update["message"]
        assert isinstance(message, dict)
        message["entities"] = _entities(text)[1:]
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(await self._recorded(), [])

    async def test_signature_after_astral_characters_is_recorded(self) -> None:
        flames = "\U0001f525" * 20
        update = signature_update(710, 97, f"{flames} @{PROMOTED} campaign_001")
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(await self._recorded(), [(CHAT, PROMOTED)])

    async def test_caption_signature_is_recorded(self) -> None:
        update = signature_update(710, 97, f"@{PROMOTED} campaign_001", caption=True)
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(await self._recorded(), [(CHAT, PROMOTED)])

    async def test_bot_sender_signature_is_deleted_and_recorded(self) -> None:
        update = signature_update(710, 97, f"@{PROMOTED} campaign_001", sender=50, is_bot=True)
        self.assertEqual(await self._deliver(update), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(self.telegram.calls_named("restrictChatMember"), [])
        self.assertEqual(await self._recorded(), [(CHAT, PROMOTED)])

    async def test_established_member_signature_records_nothing(self) -> None:
        await self.database.prepare("INSERT INTO member_activity VALUES (?, ?, 44, 10)").bind(BOT_ID, CHAT).run()
        self.assertEqual(await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001", sender=44)), 200)
        self.assertEqual(self._deleted(), [])
        self.assertEqual(await self._recorded(), [])

    async def test_protected_administrator_signature_records_nothing(self) -> None:
        self.telegram.status = "administrator"
        self.assertEqual(await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001", sender=45)), 200)
        self.assertEqual(self._deleted(), [])
        self.assertEqual(await self._recorded(), [])

    async def test_listed_reporter_signature_records_nothing(self) -> None:
        self.assertEqual(await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001", sender=99)), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(await self._recorded(), [])

    async def test_message_already_deleted_by_its_author_records_nothing(self) -> None:
        self.telegram.messages.discard(97)
        self.assertEqual(await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001")), 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual(await self._recorded(), [])

    async def test_unavailable_storage_keeps_the_moderation(self) -> None:
        # A view accepts the lookup but rejects the insert, isolating the write failure.
        await self.database.prepare("DROP TABLE signature_mention_handles").run()
        await self.database.prepare(
            "CREATE VIEW signature_mention_handles AS SELECT 0 AS bot_id, 0 AS chat_id, '' AS handle WHERE 0"
        ).run()
        with self.assertLogs("anti_fwd_spam.moderation", "WARNING"):
            status = await self._deliver(signature_update(710, 97, f"@{PROMOTED} campaign_001"))
        self.assertEqual(status, 200)
        self.assertEqual(self._deleted(), [97])
        self.assertEqual([call["user_id"] for call in self.telegram.calls_named("restrictChatMember")], [42])
