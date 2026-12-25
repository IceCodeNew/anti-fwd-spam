from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

from anti_fwd_spam.evidence import RETENTION_SECONDS, PendingReview, ReportStore
from anti_fwd_spam.model import ModelConfig
from anti_fwd_spam.moderation import Moderator
from anti_fwd_spam.policy import Config, ConfigError
from anti_fwd_spam.tasks import ModelTasks
from tests.test_model import StreamingResponse

if TYPE_CHECKING:
    import builtins

    from anti_fwd_spam.actions import AppResponse

NOW = 1_800_000_000
BOT_ID = 123
CONFIG = Config("123:token", "secret", frozenset({99}), "review-secret")
MODELS = (ModelConfig("https://model.invalid/decisions", "test", "test-key"),)
TARGET_TEXT = "Easy income opportunity, contact me to join today"
COVERED_TEXT = "💰💰💰💰"
COVERED_BIO = "定位找人 司法冻结 户籍资料"


class Statement:
    def __init__(self, database: Database, sql: str) -> None:
        self.database, self.sql = database, sql
        self.parameters = ()

    def bind(self, *parameters: object) -> Statement:
        self.parameters = parameters
        return self

    async def first(self) -> SimpleNamespace | None:
        row = self.database.connection.execute(self.sql, self.parameters).fetchone()
        return SimpleNamespace(**dict(row)) if row is not None else None

    async def run(self) -> None:
        self.database.connection.execute(self.sql, self.parameters).fetchall()

    async def all(self) -> SimpleNamespace:
        rows = self.database.connection.execute(self.sql, self.parameters).fetchall()
        return SimpleNamespace(results=[SimpleNamespace(**dict(row)) for row in rows])


class Database:
    def __init__(self) -> None:
        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        for path in sorted(migrations.glob("*.sql")):
            self.connection.executescript(path.read_text())

    def prepare(self, sql: str) -> Statement:
        return Statement(self, sql)

    async def batch(self, statements: list[Statement]) -> list[SimpleNamespace]:
        self.connection.execute("BEGIN")
        try:
            results = [await statement.all() for statement in statements]
            self.connection.execute("COMMIT")
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        return results


class Response:
    def __init__(self, payload: object, status: int = 200) -> None:
        self.status = status
        self.body = json.dumps(payload).encode()

    async def bytes(self) -> builtins.bytes:
        return self.body


class Telegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.faults: set[str] = set()
        self.messages = {80, 81, 95}
        self.status = "member"

    async def __call__(
        self, url: str, *, method: str, headers: dict[str, str], body: str | None = None, **_: object
    ) -> StreamingResponse | Response:
        assert body is not None
        assert method == "POST"
        assert headers["content-type"] == "application/json"
        name = url.rsplit("/", 1)[1]
        parameters = json.loads(body)
        self.calls.append((name, parameters))
        if name in self.faults:
            return Response({"ok": False, "error_code": 429}, 429)
        if f"{name}:403" in self.faults:
            return Response({"ok": False, "error_code": 403, "description": "Forbidden"}, 403)
        if name == "getChatMember":
            return Response({"ok": True, "result": {"status": self.status, "user": {"id": parameters["user_id"]}}})
        if name == "deleteMessage" and parameters["message_id"] not in self.messages:
            return Response(
                {"ok": False, "error_code": 400, "description": "Bad Request: message to delete not found"}, 400
            )
        if name == "deleteMessage":
            self.messages.discard(parameters["message_id"])
        return Response({"ok": True, "result": True})

    def calls_named(self, name: str) -> list[dict[str, object]]:
        return [parameters for called, parameters in self.calls if called == name]


def _streamed(data: bytes) -> StreamingResponse:
    async def read_body() -> bytes:
        return data

    return StreamingResponse(read_body, asyncio.Event())


class StickerTelegram(Telegram):
    """Serve a sticker file and a canned image classification alongside the Telegram fake."""

    def __init__(self) -> None:
        super().__init__()
        self.probability: float | None = 0.97
        self.decision_body: str | None = None
        self.decision_calls = 0
        fixtures = json.loads(Path(__file__).with_name("sticker-images.json").read_text())
        self.image = base64.b64decode(fixtures["promo"])

    async def __call__(
        self, url: str, *, method: str, headers: dict[str, str], body: str | None = None, **_: object
    ) -> StreamingResponse | Response:
        if "/file/bot" in url:
            return _streamed(self.image)
        if url.endswith("/decisions"):
            self.decision_body = body
            self.decision_calls += 1
            answers: object = (
                [{"name": "spam", "type": "predicate", "probability": self.probability}]
                if self.probability is not None
                else []
            )
            return _streamed(json.dumps({"answers": answers}).encode())
        if url.rsplit("/", 1)[-1] == "getFile":
            return _streamed(
                json.dumps(
                    {"ok": True, "result": {"file_path": "stickers/file_1.webp", "file_size": len(self.image)}}
                ).encode()
            )
        return await super().__call__(url, method=method, headers=headers, body=body)


def target_message() -> dict[str, object]:
    return {
        "message_id": 81,
        "date": NOW,
        "chat": {"id": -100, "type": "supergroup"},
        "from": {"id": 33, "is_bot": False, "first_name": "Spammer"},
        "text": TARGET_TEXT,
    }


def report_update(update_id: int = 500, reporter: int = 42) -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 95,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": reporter, "is_bot": False, "first_name": "Member"},
            "text": "@test_bot spam",
            "entities": [{"type": "mention", "offset": 0, "length": 9}],
            "reply_to_message": target_message(),
        },
    }


def sticker_report_update(update_id: int = 500, reporter: int = 42) -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 95,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": reporter, "is_bot": False, "first_name": "Member"},
            "text": "@test_bot",
            "entities": [{"type": "mention", "offset": 0, "length": 9}],
            "reply_to_message": {
                "message_id": 81,
                "date": NOW,
                "chat": {"id": -100, "type": "supergroup"},
                "from": {"id": 33, "is_bot": False, "first_name": "Spammer"},
                "sticker": {
                    "file_id": "sticker-file-1",
                    "file_unique_id": "stk1",
                    "set_name": "Example_Set",
                    "emoji": "👍",
                },
            },
        },
    }


def source_command_update(
    update_id: int = 501, reporter: int = 42, target: dict[str, object] | None = None
) -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 96,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": reporter, "is_bot": False, "first_name": "Member"},
            "text": "/bs",
            "entities": [{"type": "bot_command", "offset": 0, "length": 3}],
            "reply_to_message": target if target is not None else target_message(),
        },
    }


def dm_sample_update(
    update_id: int = 600,
    submitter: int = 99,
    origin: dict[str, object] | None = None,
    **message_fields: object,
) -> dict[str, object]:
    message: dict[str, object] = {
        "message_id": 120,
        "date": NOW,
        "chat": {"id": submitter, "type": "private"},
        "from": {"id": submitter, "is_bot": False, "first_name": "Reporter"},
        "text": TARGET_TEXT,
        "forward_origin": origin
        if origin is not None
        else {
            "type": "user",
            "date": NOW,
            "sender_user": {"id": 33, "is_bot": False, "first_name": "Spammer"},
        },
    }
    message.update(message_fields)
    return {"update_id": update_id, "message": message}


class ReviewQueueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.store = ReportStore(self.database)
        self.telegram = Telegram()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", ())
        await self.store.remember_message(BOT_ID, -100, 80, 33, NOW)
        await self.store.remember_message(BOT_ID, -100, 81, 33, NOW)

    async def dispatch(self, update: dict[str, object]) -> AppResponse:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
        return response

    async def queued(self) -> list[SimpleNamespace]:
        rows = await self.database.prepare("SELECT * FROM pending_reviews").all()
        return rows.results

    async def test_unlisted_report_is_queued_with_target_payload(self) -> None:
        """user: Given an unlisted member's reply report, When it is recorded, Then a review carries the target."""
        response = await self.dispatch(report_update())
        self.assertEqual(response.status, 200)
        rows = await self.queued()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(
            (row.chat_id, row.target_message_id, row.target_sender_id, row.reporter_id), (-100, 81, 33, 42)
        )
        payload = json.loads(row.payload_json)
        self.assertEqual(payload["kind"], "report")
        self.assertEqual(payload["target"]["state"]["message"]["text"], TARGET_TEXT)
        self.assertEqual(payload["target"]["state"]["nickname"], "Spammer")
        pending = await self.moderator.list_pending_reviews(10)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["update_id"], 500)
        assert isinstance(pending[0]["payload"], dict)
        self.assertEqual(pending[0]["payload"]["spam_threshold"], 0.90)

    async def test_review_lists_default_threshold_for_stored_rows_without_one(self) -> None:
        """user: Given a queued review without a stored threshold, When listed, Then it carries the default cutoff."""
        await self.store.enqueue_review(
            BOT_ID,
            PendingReview(
                update_id=701,
                chat_id=-100,
                target_message_id=81,
                target_sender_id=33,
                reporter_id=42,
                payload_json='{"kind":"report","target":{"chat_id":-100}}',
                created_at=NOW,
            ),
        )
        (entry,) = await self.moderator.list_pending_reviews(10)
        assert isinstance(entry["payload"], dict)
        self.assertEqual(entry["payload"]["spam_threshold"], 0.90)

    async def test_unavailable_history_delays_review_until_retry(self) -> None:
        """user: A history lookup failure must not queue an established sender with a lower cutoff."""
        await self.database.prepare("INSERT INTO member_activity VALUES (123, -100, 33, 10)").run()
        await self.database.prepare("ALTER TABLE member_activity RENAME TO unavailable_activity").run()
        self.assertEqual((await self.dispatch(source_command_update())).status, 503)
        self.assertEqual(await self.moderator.list_pending_reviews(10), [])
        await self.database.prepare("ALTER TABLE unavailable_activity RENAME TO member_activity").run()
        with patch("time.time", return_value=NOW + 60):
            self.assertEqual((await self.dispatch(source_command_update())).status, 200)
        (entry,) = await self.moderator.list_pending_reviews(10)
        assert isinstance(entry["payload"], dict)
        self.assertEqual(entry["payload"]["spam_threshold"], 0.95)
        with patch("time.time", return_value=NOW + RETENTION_SECONDS):
            self.assertEqual(await self.moderator.list_pending_reviews(10), [])

    async def test_unlisted_bare_source_command_is_queued(self) -> None:
        """user: Given an unlisted bare /bs reply, When it is recorded, Then the same review queue receives it."""
        await self.dispatch(source_command_update())
        rows = await self.queued()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].update_id, 501)

    async def test_redelivery_does_not_duplicate_the_review(self) -> None:
        """user: Redelivery keeps the original review even if member history becomes unavailable."""
        await self.database.prepare("INSERT INTO member_activity VALUES (123, -100, 33, 10)").run()
        self.assertEqual((await self.dispatch(report_update())).status, 200)
        (original,) = await self.moderator.list_pending_reviews(10)
        assert isinstance(original["payload"], dict)
        self.assertEqual(original["payload"]["spam_threshold"], 0.95)
        await self.database.prepare("ALTER TABLE member_activity RENAME TO unavailable_activity").run()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", ())
        self.assertEqual((await self.dispatch(report_update())).status, 200)
        self.assertEqual(await self.moderator.list_pending_reviews(10), [original])
        self.assertEqual((await self.moderator.resolve_review(500, "not_spam")).status, 200)
        self.assertEqual((await self.dispatch(report_update())).status, 200)
        self.assertEqual(await self.moderator.list_pending_reviews(10), [])
        self.assertEqual(len(await self.queued()), 1)

    async def test_listed_report_is_sampled_not_queued(self) -> None:
        """user: Given a listed reporter's report, When it moderates directly, Then it is kept as a sample."""
        await self.dispatch(report_update(reporter=99))
        self.assertEqual(await self.moderator.list_pending_reviews(10), [])
        samples = await self.moderator.list_review_samples(10)
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0]["update_id"], 500)
        self.assertEqual(samples[0]["outcome"], "banned")
        row = (await self.queued())[0]
        self.assertEqual((row.verdict, row.outcome), ("spam", "banned"))
        self.assertIsNotNone(row.resolved_at)
        self.assertNotEqual(row.payload_json, "")
        payload = json.loads(row.payload_json)
        self.assertEqual(payload["target"]["state"]["message"]["text"], TARGET_TEXT)
        self.assertEqual(await self.store.review_samples(BOT_ID, NOW + RETENTION_SECONDS + 1, 10), [])

    async def test_listed_report_redelivery_does_not_duplicate_the_sample(self) -> None:
        """user: Given a redelivered listed report, When recorded twice, Then one sample stays stored."""
        await self.dispatch(report_update(reporter=99))
        await self.dispatch(report_update(reporter=99))
        self.assertEqual(len(await self.moderator.list_review_samples(10)), 1)

    async def test_listed_source_command_is_sampled_with_its_source(self) -> None:
        """user: Given a listed /bs on a bot message, When it moderates, Then the sample carries the source."""
        bot_target: dict[str, object] = {
            "message_id": 81,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": 22, "is_bot": True, "first_name": "Source Bot"},
            "text": TARGET_TEXT,
        }
        await self.dispatch(source_command_update(reporter=99, target=bot_target))
        samples = await self.moderator.list_review_samples(10)
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0]["outcome"], "banned")
        row = (await self.queued())[0]
        self.assertEqual(json.loads(row.payload_json)["source_id"], 22)

    async def test_resolved_unlisted_review_is_not_a_sample(self) -> None:
        """user: Given a resolved unlisted review, When samples are listed, Then its cleared payload stays out."""
        await self.dispatch(report_update())
        await self.moderator.resolve_review(500, "not_spam")
        self.assertEqual(await self.moderator.list_review_samples(10), [])

    async def test_resolve_not_spam_keeps_the_message(self) -> None:
        """user: Given a queued report, When the verdict is not spam, Then the message stays and the review closes."""
        await self.dispatch(report_update())
        response = await self.moderator.resolve_review(500, "not_spam")
        self.assertEqual(response.status, 200)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.assertIn(81, self.telegram.messages)
        self.assertEqual(await self.moderator.list_pending_reviews(10), [])
        row = (await self.queued())[0]
        self.assertEqual((row.verdict, row.outcome), ("not_spam", "kept"))
        self.assertEqual(row.payload_json, "")

    async def test_resolve_spam_replays_the_listed_report_action(self) -> None:
        """user: Given a queued report, When the verdict is spam, Then the sender is banned like a listed report."""
        await self.dispatch(report_update())
        response = await self.moderator.resolve_review(500, "spam")
        self.assertEqual(response.status, 200)
        self.assertEqual(
            self.telegram.calls_named("banChatMember"), [{"chat_id": -100, "user_id": 33, "until_date": 0}]
        )
        deleted = {call["message_id"] for call in self.telegram.calls_named("deleteMessage")}
        self.assertIn(81, deleted)
        self.assertIn(95, deleted)
        self.assertEqual(self.telegram.calls_named("deleteMessages"), [{"chat_id": -100, "message_ids": [80, 81]}])
        self.assertTrue(await self.store.is_blacklisted(BOT_ID, 33))
        row = (await self.queued())[0]
        self.assertEqual((row.verdict, row.outcome), ("spam", "banned"))
        again = await self.moderator.resolve_review(500, "spam")
        self.assertIn("already resolved", again.body)
        self.assertEqual(len(self.telegram.calls_named("banChatMember")), 1)

    async def test_resolve_spam_on_an_administrator_deletes_the_target_without_a_ban(self) -> None:
        """user: Given a report on an administrator, When the verdict is spam, Then only the target is deleted."""
        self.telegram.status = "administrator"
        await self.dispatch(report_update())
        response = await self.moderator.resolve_review(500, "spam")
        self.assertEqual(response.status, 200)
        self.assertEqual(self.telegram.calls_named("banChatMember"), [])
        self.assertIn(81, {call["message_id"] for call in self.telegram.calls_named("deleteMessage")})
        self.assertFalse(await self.store.is_blacklisted(BOT_ID, 33))
        row = (await self.queued())[0]
        self.assertEqual(row.outcome, "deleted")

    async def test_resolve_spam_bans_the_sender_when_the_target_is_already_absent(self) -> None:
        """user: Given the target vanished first, When the verdict is spam, Then the sender is still banned."""
        self.telegram.messages.discard(81)
        await self.dispatch(report_update())
        response = await self.moderator.resolve_review(500, "spam")
        self.assertEqual(response.status, 200)
        self.assertEqual(
            self.telegram.calls_named("banChatMember"), [{"chat_id": -100, "user_id": 33, "until_date": 0}]
        )
        row = (await self.queued())[0]
        self.assertEqual(row.outcome, "banned")

    async def test_resolve_spam_retries_after_a_temporary_failure(self) -> None:
        """user: Given a temporary delete failure, When resolving, Then the review stays pending for a retry."""
        await self.dispatch(report_update())
        self.telegram.faults.add("deleteMessage")
        response = await self.moderator.resolve_review(500, "spam")
        self.assertEqual(response.status, 503)
        self.assertEqual(len(await self.moderator.list_pending_reviews(10)), 1)
        self.telegram.faults.clear()
        response = await self.moderator.resolve_review(500, "spam")
        self.assertEqual(response.status, 200)
        self.assertNotIn(81, self.telegram.messages)
        self.assertEqual(len(self.telegram.calls_named("banChatMember")), 1)
        self.assertTrue(await self.store.is_blacklisted(BOT_ID, 33))

    async def test_resolve_spam_is_superseded_by_a_newer_allow(self) -> None:
        """user: Given a newer /allow for the sender, When the verdict is spam, Then the deletion is fenced off."""
        await self.dispatch(report_update())
        await self.store.save((BOT_ID, 999), json.dumps(report_update(999)), NOW, 0)
        await self.store.pin_command_source(BOT_ID, 999, 33)
        await self.store.request_allow(BOT_ID, 999)
        response = await self.moderator.resolve_review(500, "spam")
        self.assertEqual(response.status, 200)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.assertEqual(self.telegram.calls_named("banChatMember"), [])
        row = (await self.queued())[0]
        self.assertEqual(row.outcome, "superseded_by_allow")

    async def test_resolve_spam_registers_a_bare_bs_source(self) -> None:
        """user: Given an unlisted bare /bs on a bot message, When spam, Then its source is registered and banned."""
        bot_target: dict[str, object] = {
            "message_id": 81,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": 22, "is_bot": True, "first_name": "Source Bot"},
            "text": TARGET_TEXT,
        }
        await self.dispatch(source_command_update(target=bot_target))
        rows = await self.queued()
        self.assertEqual(json.loads(rows[0].payload_json)["source_id"], 22)
        response = await self.moderator.resolve_review(501, "spam")
        self.assertEqual(response.status, 200)
        self.assertEqual(await self.store.matching_sources(frozenset({22})), (22,))
        self.assertIn({"chat_id": -100, "user_id": 22, "until_date": 0}, self.telegram.calls_named("banChatMember"))
        row = (await self.queued())[0]
        self.assertEqual(row.outcome, "banned")

    async def test_resolve_spam_registers_a_bare_bs_sticker_set(self) -> None:
        """user: Given an unlisted bare /bs on a sticker, When spam, Then its set is registered like a listed /bs."""
        sticker_target: dict[str, object] = {
            "message_id": 81,
            "date": NOW,
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": 33, "is_bot": False, "first_name": "Spammer"},
            "sticker": {"set_name": "Spam_Set", "file_unique_id": "stk1", "emoji": "x"},
        }
        await self.dispatch(source_command_update(target=sticker_target))
        response = await self.moderator.resolve_review(501, "spam")
        self.assertEqual(response.status, 200)
        self.assertTrue(await self.store.is_sticker_blacklisted(BOT_ID, "spam_set", whole_set=True))
        self.assertIn({"chat_id": -100, "user_id": 33, "until_date": 0}, self.telegram.calls_named("banChatMember"))

    async def test_resolve_rejects_unknown_reviews_and_verdicts(self) -> None:
        """user: Given an unknown review or verdict, When resolving, Then the request is rejected without action."""
        unknown = await self.moderator.resolve_review(424242, "spam")
        self.assertEqual(unknown.status, 404)
        self.assertEqual(unknown.body, "review not found")
        await self.dispatch(report_update())
        self.assertEqual((await self.moderator.resolve_review(500, "maybe")).status, 400)
        self.assertEqual(len(await self.moderator.list_pending_reviews(10)), 1)

    async def test_review_payload_update_skips_a_resolved_review(self) -> None:
        """user: Given a resolved review, When a late enrichment arrives, Then the recorded verdict wins."""
        await self.dispatch(report_update())
        self.assertTrue(await self.store.update_review_payload(BOT_ID, 500, '{"sticker_spam_probability": 0.97}'))
        row = (await self.queued())[0]
        self.assertEqual(json.loads(row.payload_json)["sticker_spam_probability"], 0.97)
        await self.moderator.resolve_review(500, "not_spam")
        self.assertFalse(await self.store.update_review_payload(BOT_ID, 500, '{"sticker_spam_probability": 0.01}'))
        row = (await self.queued())[0]
        self.assertEqual(row.payload_json, "")

    async def test_expired_report_cannot_be_replayed_before_cleanup(self) -> None:
        """user: A reviewer cannot act on expired evidence while the cleanup job is pending."""
        await self.dispatch(report_update())
        with patch("time.time", return_value=NOW + RETENTION_SECONDS):
            self.assertEqual(await self.moderator.list_pending_reviews(10), [])
            response = await self.moderator.resolve_review(500, "spam")
        self.assertEqual(response.status, 404)
        self.assertEqual(response.body, "review not found")
        self.assertIsNone((await self.queued())[0].resolved_at)
        self.assertEqual(self.telegram.calls_named("banChatMember"), [])
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])

    async def test_expired_reviews_leave_the_queue(self) -> None:
        """user: Given a review past its retention, When expiry runs, Then it no longer awaits a verdict."""
        await self.store.enqueue_review(
            BOT_ID,
            PendingReview(
                update_id=700,
                chat_id=-100,
                target_message_id=81,
                target_sender_id=33,
                reporter_id=42,
                payload_json="{}",
                created_at=NOW - RETENTION_SECONDS - 1,
            ),
        )
        self.assertEqual(await self.store.pending_reviews(BOT_ID, NOW, 10), [])
        await self.store.expire(NOW)
        self.assertEqual(await self.queued(), [])


class DmSampleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.time = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.store = ReportStore(self.database)
        self.telegram: Telegram = Telegram()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", ())

    async def dispatch(self, update: dict[str, object]) -> AppResponse:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
        return response

    async def queued(self) -> list[SimpleNamespace]:
        rows = await self.database.prepare("SELECT * FROM pending_reviews").all()
        return rows.results

    async def test_listed_reporter_forward_is_queued_as_sample(self) -> None:
        """user: Given a listed reporter's private forward, When it arrives, Then a dm_sample review is queued."""
        response = await self.dispatch(dm_sample_update())
        self.assertEqual((response.status, response.body), (200, "sample recorded"))
        rows = await self.queued()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row.chat_id, row.target_message_id, row.target_sender_id, row.reporter_id), (99, 120, 33, 99))
        payload = json.loads(row.payload_json)
        self.assertEqual(payload["kind"], "dm_sample")
        self.assertEqual(payload["spam_threshold"], 0.90)
        self.assertEqual(payload["target"]["state"]["nickname"], "Spammer")
        self.assertEqual(payload["target"]["state"]["message"]["text"], TARGET_TEXT)
        acknowledgements = self.telegram.calls_named("sendMessage")
        self.assertEqual(len(acknowledgements), 1)
        self.assertEqual(acknowledgements[0]["chat_id"], 99)

    async def test_unlisted_forward_is_queued_as_untrusted(self) -> None:
        """user: Given an unlisted account's private forward, When queued, Then the payload marks its submitter."""
        response = await self.dispatch(dm_sample_update(submitter=42))
        self.assertEqual((response.status, response.body), (200, "sample recorded"))
        await self.dispatch(dm_sample_update(update_id=601, submitter=99))
        payloads = [json.loads(row.payload_json) for row in await self.queued()]
        self.assertEqual(
            [(item["kind"], item["submitter"]) for item in payloads],
            [("dm_sample", "unlisted"), ("dm_sample", "listed")],
        )
        self.assertEqual([item["spam_threshold"] for item in payloads], [0.90, 0.90])
        self.assertEqual([call["chat_id"] for call in self.telegram.calls_named("sendMessage")], [42, 99])

    async def test_bot_submission_is_ignored(self) -> None:
        """user: Given a bot's private forward, When it arrives, Then nothing is queued or acknowledged."""
        response = await self.dispatch(dm_sample_update(**{"from": {"id": 42, "is_bot": True, "first_name": "Bot"}}))
        self.assertEqual((response.status, response.body), (200, "ignored"))
        self.assertEqual(await self.queued(), [])
        self.assertEqual(self.telegram.calls, [])

    async def test_bulk_unlisted_forwards_are_all_queued(self) -> None:
        """user: Given one unlisted account forwards dozens of messages, When they arrive, Then all are queued."""
        for i in range(30):
            self.assertEqual(
                (await self.dispatch(dm_sample_update(600 + i, 42, message_id=120 + i))).body, "sample recorded"
            )
        self.assertEqual(len(await self.queued()), 30)

    async def test_covered_forward_is_explained_then_deleted(self) -> None:
        """user: Given a forward that local rules match, When anyone submits it, Then it is explained and deleted."""
        for update_id, submitter in ((600, 42), (601, 99)):
            with self.subTest(submitter=submitter):
                self.telegram.calls.clear()
                self.telegram.messages.add(120)
                response = await self.dispatch(dm_sample_update(update_id, submitter, text=COVERED_TEXT))
                self.assertEqual((response.status, response.body), (200, "sample covered"))
                self.assertEqual([name for name, _ in self.telegram.calls], ["sendMessage", "deleteMessage"])
                reply, deletion = (params for _, params in self.telegram.calls)
                self.assertEqual(reply["reply_parameters"], {"message_id": 120, "allow_sending_without_reply": True})
                self.assertEqual(deletion, {"chat_id": submitter, "message_id": 120})
        self.assertEqual(await self.queued(), [])

    async def test_registered_handles_and_stickers_count_as_covered(self) -> None:
        """user: Given global handle/sticker lists, When forwarded even by listed senders, Then they are covered."""
        await self.store.add_mention_handle(BOT_ID, "promo_handle", NOW)
        await self.store.add_signature_handles(BOT_ID, 42, frozenset({"sig_bot"}), NOW)
        await self.store.add_sticker(BOT_ID, "promopack", NOW, whole_set=True)
        listed = {"type": "user", "date": NOW, "sender_user": {"id": 99, "is_bot": False, "first_name": "Listed"}}
        cases: tuple[tuple[dict[str, object], str, dict[str, object] | None], ...] = (
            (
                {"text": "see @promo_handle", "entities": [{"type": "mention", "offset": 4, "length": 13}]},
                "covered",
                listed,
            ),
            (
                {"text": "see @sig_bot now", "entities": [{"type": "mention", "offset": 4, "length": 8}]},
                "recorded",
                None,
            ),
            (
                {"text": None, "sticker": {"emoji": "🎯", "set_name": "PromoPack", "file_unique_id": "AgAD"}},
                "covered",
                None,
            ),
        )
        for index, (fields, expected, origin) in enumerate(cases):
            with self.subTest(fields=fields):
                update = dm_sample_update(update_id=600 + index, submitter=42, origin=origin)
                assert isinstance(update["message"], dict)
                update["message"].update(fields)
                self.assertIn(expected, (await self.dispatch(update)).body)

    async def test_failed_explanation_or_cleanup_retries_without_losing_forward(self) -> None:
        """user: Given reply or delete fails, When covered, Then reply failure keeps it and outcomes match."""
        self.telegram.faults.add("sendMessage")
        self.assertEqual((await self.dispatch(dm_sample_update(submitter=42, text=COVERED_TEXT))).status, 503)
        self.assertEqual(self.telegram.calls_named("deleteMessage"), [])
        self.telegram.faults = {"deleteMessage"}
        response = await self.dispatch(dm_sample_update(update_id=601, submitter=42, text=COVERED_TEXT))
        self.assertEqual((response.status, response.body), (503, "sample covered; cleanup pending retry"))
        self.telegram.faults = {"deleteMessage:403"}
        response = await self.dispatch(dm_sample_update(update_id=602, submitter=42, text=COVERED_TEXT))
        self.assertEqual((response.status, response.body), (200, "sample covered; cleanup rejected"))

    async def test_private_message_without_forward_is_ignored(self) -> None:
        """user: Given a listed reporter's plain private message, When it arrives, Then nothing is queued."""
        update = dm_sample_update()
        message = update["message"]
        assert isinstance(message, dict)
        del message["forward_origin"]
        response = await self.dispatch(update)
        self.assertEqual((response.status, response.body), (200, "ignored"))
        self.assertEqual(await self.queued(), [])

    async def test_hidden_origin_keeps_only_the_visible_name(self) -> None:
        """user: Given a hidden-origin forward, When it is queued, Then only the visible name describes the sender."""
        origin: dict[str, object] = {"type": "hidden_user", "date": NOW, "sender_user_name": "Hidden Spammer"}
        response = await self.dispatch(dm_sample_update(origin=origin))
        self.assertEqual(response.status, 200)
        rows = await self.queued()
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0].target_sender_id)
        payload = json.loads(rows[0].payload_json)
        self.assertEqual(payload["target"]["state"]["nickname"], "Hidden Spammer")

    async def test_resolve_spam_records_the_sample_without_moderation(self) -> None:
        """user: Given a queued sample, When the verdict is spam, Then it is recorded and nobody is moderated."""
        await self.dispatch(dm_sample_update())
        self.telegram.calls.clear()
        response = await self.moderator.resolve_review(600, "spam")
        self.assertEqual((response.status, response.body), (200, "review resolved; sample_recorded"))
        self.assertEqual(self.telegram.calls, [])
        rows = await self.queued()
        self.assertEqual(rows[0].outcome, "sample_recorded")

    async def test_resolve_not_spam_keeps_the_sample(self) -> None:
        """user: Given a queued sample, When the verdict is not_spam, Then it closes as kept."""
        await self.dispatch(dm_sample_update())
        self.telegram.calls.clear()
        response = await self.moderator.resolve_review(600, "not_spam")
        self.assertEqual((response.status, response.body), (200, "review resolved; kept"))
        self.assertEqual(self.telegram.calls, [])
        row = (await self.queued())[0]
        self.assertEqual((row.verdict, row.outcome), ("not_spam", "kept"))

    async def test_redelivery_does_not_duplicate_the_sample(self) -> None:
        """user: Given the same forward delivered twice, When both arrive, Then one sample is queued."""
        await self.dispatch(dm_sample_update())
        await self.dispatch(dm_sample_update())
        self.assertEqual(len(await self.queued()), 1)
        self.assertEqual(len(self.telegram.calls_named("sendMessage")), 1)

    async def sources(self) -> list[SimpleNamespace]:
        rows = await self.database.prepare("SELECT * FROM blacklisted_sources").all()
        return rows.results

    async def sticker_sets(self) -> list[SimpleNamespace]:
        rows = await self.database.prepare("SELECT * FROM blacklisted_sticker_sets").all()
        return rows.results

    async def test_forwarded_command_is_queued_as_a_sample_and_registers_nothing(self) -> None:
        """user: Given a private forward beginning with /bs, When it arrives, Then it is a sample, not a command."""
        response = await self.dispatch(
            dm_sample_update(
                text="/bs @victim",
                entities=[{"type": "bot_command", "offset": 0, "length": 3}],
            )
        )
        self.assertEqual((response.status, response.body), (200, "sample recorded"))
        rows = await self.queued()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0].payload_json)["kind"], "dm_sample")
        self.assertEqual(await self.sources(), [])
        self.assertEqual(len(self.telegram.calls_named("sendMessage")), 1)

    async def test_forwarded_command_in_a_group_registers_nothing(self) -> None:
        """user: Given a group forward beginning with /bs, When it arrives, Then no source is registered."""
        response = await self.dispatch(
            dm_sample_update(
                chat={"id": -100123, "type": "supergroup"},
                text="/bs @victim",
                entities=[{"type": "bot_command", "offset": 0, "length": 3}],
            )
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(await self.sources(), [])
        self.assertEqual(self.telegram.calls_named("sendMessage"), [])
        self.assertEqual(await self.queued(), [])

    async def test_edited_forward_is_ignored(self) -> None:
        """user: Given an edited private forward, When it arrives, Then nothing is queued or acknowledged."""
        update = dm_sample_update()
        message = update.pop("message")
        assert isinstance(message, dict)
        update["edited_message"] = message
        response = await self.dispatch(update)
        self.assertEqual((response.status, response.body), (200, "ignored"))
        self.assertEqual(await self.queued(), [])
        self.assertEqual(self.telegram.calls, [])

    async def test_submission_is_ignored_without_a_review_secret(self) -> None:
        """user: Given no review secret, When a sample is forwarded, Then nothing is queued or acknowledged."""
        moderator = Moderator(
            Config("123:token", "secret", frozenset({99}), None), self.telegram, self.store, "test_bot", ()
        )
        response = await moderator.process("application/json", json.dumps(dm_sample_update()).encode())
        self.assertEqual((response.status, response.body), (200, "ignored"))
        self.assertEqual(await self.queued(), [])
        self.assertEqual(self.telegram.calls, [])

    async def test_chat_origin_keeps_the_sending_chat(self) -> None:
        """user: Given a forward from a chat, When it is queued, Then the sending chat and title describe the sender."""
        origin: dict[str, object] = {
            "type": "chat",
            "date": NOW,
            "sender_chat": {"id": -100777, "type": "channel", "title": "Promo Channel"},
        }
        response = await self.dispatch(dm_sample_update(origin=origin))
        self.assertEqual(response.status, 200)
        row = (await self.queued())[0]
        self.assertIsNone(row.target_sender_id)
        payload = json.loads(row.payload_json)
        self.assertEqual(payload["target"]["sender_chat_id"], -100777)
        self.assertEqual(payload["target"]["state"]["nickname"], "Promo Channel")

    async def test_channel_origin_keeps_the_sending_channel(self) -> None:
        """user: Given a forward from a channel, When it is queued, Then the channel and title describe the sender."""
        origin: dict[str, object] = {
            "type": "channel",
            "date": NOW,
            "chat": {"id": -100888, "type": "channel", "title": "Promo Channel"},
        }
        response = await self.dispatch(dm_sample_update(origin=origin))
        self.assertEqual(response.status, 200)
        payload = json.loads((await self.queued())[0].payload_json)
        self.assertEqual(payload["target"]["sender_chat_id"], -100888)
        self.assertEqual(payload["target"]["state"]["nickname"], "Promo Channel")

    async def test_unsupported_origin_is_ignored(self) -> None:
        """user: Given an origin this Worker does not support, When it arrives, Then nothing is queued."""
        response = await self.dispatch(dm_sample_update(origin={"type": "topic", "date": NOW}))
        self.assertEqual((response.status, response.body), (200, "ignored"))
        self.assertEqual(await self.queued(), [])

    async def test_sticker_sample_registers_nothing_when_resolved(self) -> None:
        """user: Given a forwarded sticker, When the verdict is spam, Then no sticker is registered."""
        update = dm_sample_update()
        message = update["message"]
        assert isinstance(message, dict)
        del message["text"]
        message["sticker"] = {"emoji": "🎯", "set_name": "PromoPack", "file_unique_id": "AgAD"}
        await self.dispatch(update)
        payload = json.loads((await self.queued())[0].payload_json)
        self.assertIsNone(payload["sticker"])
        self.telegram.calls.clear()
        response = await self.moderator.resolve_review(600, "spam")
        self.assertEqual((response.status, response.body), (200, "review resolved; sample_recorded"))
        self.assertEqual(self.telegram.calls, [])
        self.assertEqual(await self.sticker_sets(), [])

    async def reset_model_run(self, *, faults: set[str] | None = None) -> EnrichedProfileTelegram:
        self.time.return_value = NOW
        await self.database.prepare("DELETE FROM pending_reviews").run()
        await self.database.prepare("DELETE FROM model_tasks").run()
        telegram = EnrichedProfileTelegram()
        telegram.messages.add(120)
        telegram.faults = faults or set()
        self.telegram = telegram
        self.moderator = Moderator(CONFIG, telegram, self.store, "test_bot", MODELS)
        return telegram

    async def retry_later(self) -> None:
        self.time.return_value = NOW + 61
        tasks = ModelTasks(self.store, BOT_ID)
        task = await tasks.claim(NOW + 61)
        assert task is not None
        await tasks.run(task, self.telegram, CONFIG.bot_token, MODELS, NOW + 61)

    async def test_model_and_bio_matches_close_without_moderation(self) -> None:
        """user: Given live model or profile-bio match, When forwarded, Then it closes as covered without moderation."""
        # Prior /allow and member_activity on the original sender must not block or raise a sample's coverage check.
        await (
            self.database.prepare(
                "INSERT INTO reports (bot_id, update_id, subject_id, received_at, expires_at, raw_update, "
                "command_source_id, moderation_result) VALUES (?, 999, 0, ?, ?, '{}', 33, 'unbanned')"
            )
            .bind(BOT_ID, NOW, NOW + RETENTION_SECONDS)
            .run()
        )
        await self.database.prepare("INSERT INTO member_activity VALUES (?, 42, 33, 10)").bind(BOT_ID).run()
        hidden: dict[str, object] = {"type": "hidden_user", "date": NOW, "sender_user_name": "Hidden"}
        cases: tuple[tuple[int, int, float, str, dict[str, object] | None, dict[str, object]], ...] = (
            (600, 42, 0.90, "No offer", None, {}),
            (601, 99, 0.0, COVERED_BIO, None, {}),
            (602, 42, 0.0, COVERED_BIO, hidden, {"contact": {"user_id": 33, "first_name": "Card"}}),
        )
        for update_id, submitter, prob, bio, origin, fields in cases:
            with self.subTest(update_id=update_id, submitter=submitter):
                telegram = await self.reset_model_run()
                telegram.probability, telegram.bio = prob, bio
                self.assertEqual(
                    (
                        await self.dispatch(
                            dm_sample_update(update_id=update_id, submitter=submitter, origin=origin, **fields)
                        )
                    ).body,
                    "sample recorded",
                )
                (row,) = await self.queued()
                self.assertEqual((row.verdict, row.outcome, row.payload_json), ("spam", "covered", ""))
                replies = [str(call["text"]) for call in telegram.calls_named("sendMessage")]
                self.assertEqual(len(replies), 1)
                self.assertIn("现有规则已能拦截", replies[0])
                self.assertEqual(telegram.calls_named("deleteMessage"), [{"chat_id": submitter, "message_id": 120}])
                self.assertLessEqual({name for name, _ in telegram.calls}, {"getChat", "sendMessage", "deleteMessage"})
        self.assertEqual(await self.moderator.list_review_samples(10), [])

    async def test_model_miss_enriches_keeps_sticker_score_and_hides_channel_title(self) -> None:
        """user: Given live checks miss, When forwarded, Then review keeps bio/sticker score and hides channel title."""
        telegram = await self.reset_model_run()
        telegram.probability = 0.89
        await self.dispatch(dm_sample_update(submitter=42))
        (row,) = await self.queued()
        self.assertIsNone(row.resolved_at)
        text_payload = json.loads(row.payload_json)
        self.assertEqual(text_payload["target"]["state"]["bio"], telegram.bio)
        self.assertNotIn("sticker_spam_probability", text_payload)
        self.assertEqual([call["text"] for call in telegram.calls_named("sendMessage")], ["样本已记录\uff0c等待审查。"])
        self.assertEqual(telegram.calls_named("deleteMessage"), [])

        telegram = await self.reset_model_run()
        telegram.probability = 0.6
        sticker_update = dm_sample_update(update_id=601, submitter=42)
        message = sticker_update["message"]
        assert isinstance(message, dict)
        del message["text"]
        message["sticker"] = {"file_id": "sticker-file-1", "file_unique_id": "stk1", "emoji": "🎯"}
        await self.dispatch(sticker_update)
        self.assertEqual(json.loads((await self.queued())[0].payload_json)["sticker_spam_probability"], 0.6)
        self.assertEqual(telegram.decision_calls, 1)

        # Delayed private forwards (old message date) still keep a live check window and close when covered.
        telegram = await self.reset_model_run()
        telegram.probability = 0.90
        await self.dispatch(dm_sample_update(update_id=604, submitter=42, date=1))
        self.assertEqual((await self.queued())[0].outcome, "covered")

        telegram = await self.reset_model_run()
        telegram.probability = 0.0
        origin: dict[str, object] = {
            "type": "channel",
            "date": NOW,
            "chat": {"id": -100888, "type": "channel", "title": COVERED_TEXT},
        }
        await self.dispatch(dm_sample_update(update_id=602, submitter=42, origin=origin))
        assert telegram.decision_body is not None
        self.assertIn(TARGET_TEXT, telegram.decision_body)
        self.assertNotIn(COVERED_TEXT, telegram.decision_body)
        self.assertEqual(telegram.calls_named("deleteMessage"), [])

        # The model-gated bulk-ad template must reach the model even when sender bio matches a local rule.
        telegram = await self.reset_model_run()
        telegram.probability, telegram.bio = 0.0, COVERED_BIO
        bulk_ad_text = "承接广*告*戴*發\uff0c十万精准各行业裙 包效果 包效果 @promo_bot"
        await self.dispatch(dm_sample_update(update_id=603, submitter=42, text=bulk_ad_text))
        self.assertIsNone((await self.queued())[0].resolved_at)
        self.assertEqual(telegram.calls_named("deleteMessage"), [])

        # Storage failure during background check must exit cleanly without sending a premature acknowledgement.
        telegram = await self.reset_model_run()
        response = await self.moderator.process(
            "application/json", json.dumps(dm_sample_update(update_id=605, submitter=42)).encode()
        )
        self.assertEqual(response.body, "sample recorded")
        await self.database.prepare("ALTER TABLE model_tasks RENAME TO unavailable_tasks").run()
        try:
            assert self.moderator.background is not None
            await self.moderator.background
        finally:
            await self.database.prepare("ALTER TABLE unavailable_tasks RENAME TO model_tasks").run()
        self.assertEqual(telegram.calls_named("sendMessage"), [])

    async def test_rate_limited_closure_is_retried_unless_already_resolved(self) -> None:
        """user: Given Telegram limits closure, When retried, Then pending samples close and resolved ones stay."""
        for index, method in enumerate(("sendMessage", "deleteMessage")):
            with self.subTest(method=method):
                telegram = await self.reset_model_run(faults={method})
                await self.dispatch(dm_sample_update(update_id=600 + index, submitter=42 + index))
                self.assertIsNone((await self.queued())[0].resolved_at)
                self.assertIn(120, telegram.messages)
                self.assertNotIn(
                    "样本已记录\uff0c等待审查。", [call["text"] for call in telegram.calls_named("sendMessage")]
                )
                telegram.faults.clear()
                await self.retry_later()
                self.assertEqual((await self.queued())[0].outcome, "covered")
                self.assertNotIn(120, telegram.messages)
        # First verdict wins: once a reviewer resolves the sample, delayed closure must not reply or delete.
        telegram = await self.reset_model_run(faults={"sendMessage"})
        await self.dispatch(dm_sample_update(update_id=602, submitter=44))
        await self.moderator.resolve_review(602, "spam")
        telegram.calls.clear()
        telegram.faults.clear()
        await self.retry_later()
        self.assertEqual((await self.queued())[0].outcome, "sample_recorded")
        self.assertEqual(telegram.calls, [])
        self.assertIn(120, telegram.messages)


class ReviewStickerImageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.store = ReportStore(self.database)
        self.telegram = StickerTelegram()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", MODELS)
        await self.store.remember_message(BOT_ID, -100, 80, 33, NOW)
        await self.store.remember_message(BOT_ID, -100, 81, 33, NOW)

    async def dispatch(self, update: dict[str, object]) -> AppResponse:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
        return response

    async def queued_payload(self) -> dict[str, object]:
        rows = await self.database.prepare("SELECT * FROM pending_reviews").all()
        self.assertEqual(len(rows.results), 1)
        payload = json.loads(rows.results[0].payload_json)
        assert isinstance(payload, dict)
        return payload

    async def test_unlisted_sticker_report_carries_the_image_classification(self) -> None:
        """user: Given an unlisted report on a sticker, When it is recorded, Then the review carries the image score."""
        response = await self.dispatch(sticker_report_update())
        self.assertEqual(response.status, 200)
        payload = await self.queued_payload()
        self.assertEqual(payload["sticker_spam_probability"], 0.97)
        self.assertIsNone(payload["sticker"])
        assert self.telegram.decision_body is not None
        self.assertIn("data:image/webp;base64,", self.telegram.decision_body)
        target = payload["target"]
        assert isinstance(target, dict)
        state = target["state"]
        assert isinstance(state, dict)
        message = state["message"]
        assert isinstance(message, dict)
        self.assertEqual(message["sticker"], {"emoji": "👍", "set_name": "Example_Set"})

    async def test_redelivered_sticker_report_retains_the_original_score(self) -> None:
        """user: Given a scored sticker review, When the report is redelivered, Then its score stays the same."""
        await self.dispatch(sticker_report_update())
        (original,) = await self.moderator.list_pending_reviews(10)
        assert isinstance(original["payload"], dict)
        self.assertEqual(original["payload"]["sticker_spam_probability"], 0.97)

        self.telegram.probability = 0.01
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", MODELS)
        self.assertEqual((await self.dispatch(sticker_report_update())).status, 200)
        self.assertEqual(await self.moderator.list_pending_reviews(10), [original])

    async def test_unlisted_sticker_report_is_queued_when_the_image_is_unreadable(self) -> None:
        """user: Given a sticker whose image cannot be read, When recorded, Then the review is queued unchanged."""
        self.telegram.image = b"not a sticker image"
        response = await self.dispatch(sticker_report_update())
        self.assertEqual(response.status, 200)
        payload = await self.queued_payload()
        self.assertNotIn("sticker_spam_probability", payload)

    async def test_unlisted_sticker_report_is_queued_when_classification_fails(self) -> None:
        """user: Given a model answer that carries no score, When recorded, Then the review is queued unchanged."""
        self.telegram.probability = None
        response = await self.dispatch(sticker_report_update())
        self.assertEqual(response.status, 200)
        payload = await self.queued_payload()
        self.assertNotIn("sticker_spam_probability", payload)

    async def test_sticker_report_with_external_review_disabled_skips_the_provider(self) -> None:
        """user: Given external review is disabled, When a sticker is reported, Then its image stays private."""
        config = Config(CONFIG.bot_token, CONFIG.webhook_secret, CONFIG.reporter_ids)
        self.moderator = Moderator(config, self.telegram, self.store, "test_bot", MODELS)
        self.assertEqual((await self.dispatch(sticker_report_update())).status, 200)
        self.assertIsNone(self.telegram.decision_body)
        self.assertNotIn("sticker_spam_probability", await self.queued_payload())

    async def test_sticker_report_without_a_configured_model_is_queued_unchanged(self) -> None:
        """user: Given no model provider, When a sticker is reported, Then the review is queued unchanged."""
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", ())
        response = await self.dispatch(sticker_report_update())
        self.assertEqual(response.status, 200)
        payload = await self.queued_payload()
        self.assertNotIn("sticker_spam_probability", payload)


class ProfileTelegram(Telegram):
    """Answer profile lookups with a sender biography that names a public channel."""

    def __init__(self) -> None:
        super().__init__()
        self.bio = "合作 @promo_channel"

    async def __call__(
        self, url: str, *, method: str, headers: dict[str, str], body: str | None = None, **_: object
    ) -> StreamingResponse | Response:
        name = url.rsplit("/", 1)[-1]
        if name == "getChat" and "getChat" not in self.faults:
            parameters = json.loads(body or "{}")
            if parameters.get("chat_id") == 33:
                return Response(
                    {"ok": True, "result": {"id": 33, "type": "private", "first_name": "Spammer", "bio": self.bio}}
                )
            if parameters.get("chat_id") == "@promo_channel":
                return Response(
                    {
                        "ok": True,
                        "result": {
                            "id": -100999,
                            "type": "channel",
                            "title": "Promo Channel",
                            "username": "promo_channel",
                            "description": "推广合作",
                        },
                    }
                )
        return await super().__call__(url, method=method, headers=headers, body=body)


class EnrichedProfileTelegram(ProfileTelegram, StickerTelegram):
    """Serve profile lookups alongside the sticker file and image classification."""


class ReviewProfileEnrichmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.store = ReportStore(self.database)
        self.telegram = ProfileTelegram()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", MODELS)
        await self.store.remember_message(BOT_ID, -100, 80, 33, NOW)
        await self.store.remember_message(BOT_ID, -100, 81, 33, NOW)

    async def dispatch(self, update: dict[str, object]) -> AppResponse:
        response = await self.moderator.process("application/json", json.dumps(update).encode())
        if self.moderator.background is not None:
            await self.moderator.background
        return response

    async def queued_payload(self) -> dict[str, object]:
        rows = await self.database.prepare("SELECT * FROM pending_reviews").all()
        self.assertEqual(len(rows.results), 1)
        payload = json.loads(rows.results[0].payload_json)
        assert isinstance(payload, dict)
        return payload

    async def test_unlisted_report_carries_the_classifiers_profile_context(self) -> None:
        """user: Given an unlisted report, When recorded, Then its state gains the classifier's profile context."""
        response = await self.dispatch(report_update())
        self.assertEqual(response.status, 200)
        payload = await self.queued_payload()
        target = payload["target"]
        assert isinstance(target, dict)
        state = target["state"]
        assert isinstance(state, dict)
        self.assertEqual(state["bio"], "合作 @promo_channel")
        self.assertEqual(
            state["profile_targets"],
            {
                "sender": [
                    {
                        "type": "channel",
                        "title": "Promo Channel",
                        "username": "promo_channel",
                        "description": "推广合作",
                    }
                ]
            },
        )

    async def test_unlisted_report_is_queued_when_profile_lookups_fail(self) -> None:
        """user: Given failing profile lookups, When a report is recorded, Then it is queued with an empty bio."""
        self.telegram.faults.add("getChat")
        response = await self.dispatch(report_update())
        self.assertEqual(response.status, 200)
        payload = await self.queued_payload()
        target = payload["target"]
        assert isinstance(target, dict)
        state = target["state"]
        assert isinstance(state, dict)
        self.assertIsNone(state["bio"])
        self.assertNotIn("profile_targets", state)

    async def test_sticker_classification_uses_the_enriched_state(self) -> None:
        """user: Given a sticker report, When its image is classified, Then the provider receives the enriched state."""
        self.telegram = EnrichedProfileTelegram()
        self.moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", MODELS)
        response = await self.dispatch(sticker_report_update())
        self.assertEqual(response.status, 200)
        payload = await self.queued_payload()
        self.assertEqual(payload["sticker_spam_probability"], 0.97)
        assert self.telegram.decision_body is not None
        self.assertIn("合作 @promo_channel", self.telegram.decision_body)


class ReviewConfigurationTests(unittest.TestCase):
    def test_review_secret_is_optional(self) -> None:
        """user: Given no review secret, When configured, Then the review endpoints stay disabled."""
        config = Config.from_values(bot_token="123:token", webhook_secret="secret")
        self.assertIsNone(config.review_secret)
        configured = Config.from_values(bot_token="123:token", webhook_secret="secret", review_secret="review-1")
        self.assertEqual(configured.review_secret, "review-1")

    def test_review_secret_rejects_unsupported_values(self) -> None:
        """user: Given a malformed review secret, When configured, Then startup fails explicitly."""
        for value in ("bad secret", "sécret", "x" * 257, 42):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                Config.from_values(bot_token="123:token", webhook_secret="secret", review_secret=value)


if __name__ == "__main__":
    unittest.main()
