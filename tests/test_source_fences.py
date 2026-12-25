from __future__ import annotations

import asyncio
import json
import sqlite3
import unittest
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

from anti_fwd_spam.evidence import ALLOW_REQUESTED, ALLOWED, RETENTION_SECONDS, EvidenceError, ReportStore
from anti_fwd_spam.model import ModelConfig
from anti_fwd_spam.moderation import Moderator
from anti_fwd_spam.policy import Config
from anti_fwd_spam.tasks import ModelTasks, Task
from tests.test_model import StreamingResponse

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from anti_fwd_spam.actions import AppResponse

NOW = 1_800_000_000
BOT_ID = 123
CONFIG = Config("123:token", "secret", frozenset({99}))
MODELS = (ModelConfig("https://model.invalid/decisions", "test", "test-key"),)
REPORTER = {"id": 99, "is_bot": False, "first_name": "Reporter"}
ALLOW_ENTITIES = [{"type": "bot_command", "offset": 0, "length": 6}]
PUNISHMENTS = frozenset({"deleteMessage", "deleteMessages", "restrictChatMember", "banChatMember"})


class Statement:
    def __init__(self, database: Database, sql: str) -> None:
        self.database, self.sql = database, sql
        self.parameters = ()

    def bind(self, *parameters: object) -> Statement:
        self.parameters = parameters
        return self

    def rows(self) -> list[SimpleNamespace]:
        rows = self.database.connection.execute(self.sql, self.parameters).fetchall()
        return [SimpleNamespace(**dict(row)) for row in rows]

    async def first(self) -> SimpleNamespace | None:
        await self.database.round_trip()
        return next(iter(self.rows()), None)

    async def run(self) -> None:
        await self.database.round_trip(read=False)
        self.rows()

    async def all(self) -> SimpleNamespace:
        await self.database.round_trip()
        return SimpleNamespace(results=self.rows())


class Database:
    def __init__(self) -> None:
        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        for path in sorted(migrations.glob("*.sql")):
            self.connection.executescript(path.read_text())
        self.round_trips = 0
        self.before_read: Callable[[], Awaitable[None]] | None = None

    async def round_trip(self, *, read: bool = True) -> None:
        # Moderation writes its progress between a fence and the action, so an event at that write goes unseen.
        self.round_trips += 1
        if read and self.before_read is not None:
            await self.before_read()

    def prepare(self, sql: str) -> Statement:
        return Statement(self, sql)

    async def batch(self, statements: list[Statement]) -> list[SimpleNamespace]:
        await self.round_trip()
        self.connection.execute("BEGIN")
        try:
            results = [SimpleNamespace(results=statement.rows()) for statement in statements]
            self.connection.execute("COMMIT")
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        return results


class Response(StreamingResponse):
    def __init__(self, payload: object, status: int = 200) -> None:
        async def read_body() -> bytes:
            return json.dumps(payload).encode()

        super().__init__(read_body, asyncio.Event())
        self.status = status


class Telegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.faults: set[str] = set()
        self.probability = 1
        self.messages = {80, 81}
        self.status = "member"

    async def __call__(
        self, url: str, *, method: str, headers: dict[str, str], body: str | None = None, **_: object
    ) -> Response:
        assert body is not None
        assert method == "POST"
        assert headers["content-type"] == "application/json"
        name = url.rsplit("/", 1)[1]
        parameters = json.loads(body)
        self.calls.append((name, parameters))
        if name in self.faults:
            return Response({"ok": False, "error_code": 429}, 429)
        if name == "decisions":
            return Response({"answers": [{"type": "predicate", "name": "spam", "probability": self.probability}]})
        result: object = True
        if name == "getChatMember":
            result = {"status": self.status, "user": {"id": parameters["user_id"]}}
        elif name == "getChat":
            result = {"id": 22, "type": "private", "first_name": "Bot", "username": "example_bot"}
        elif name == "deleteMessage":
            self.messages.discard(parameters["message_id"])
        elif name == "deleteMessages":
            self.messages.difference_update(parameters["message_ids"])
        elif name == "banChatMember":
            self.status = "kicked"
        elif name == "unbanChatMember":
            self.status = "member"
        return Response({"ok": True, "result": result})


def message(message_id: int = 81) -> dict[str, object]:
    return {
        "message_id": message_id,
        "date": NOW,
        "chat": {"id": -100, "type": "supergroup"},
        "from": {"id": 22, "is_bot": True, "first_name": "Bot"},
        "text": "An unmatched offer for the model",
    }


def allow() -> dict[str, object]:
    return {
        "update_id": 10,
        "message": {
            **message(90),
            "from": REPORTER,
            "text": "/allow 22",
            "entities": ALLOW_ENTITIES,
        },
    }


def source_command(*, chat_id: int = -100, named: bool = False) -> dict[str, object]:
    update = {
        "update_id": 11,
        "message": {
            **message(91),
            "chat": {"id": chat_id, "type": "supergroup"},
            "from": {"id": 99, "is_bot": False, "first_name": "Reporter"},
            "text": "/bs",
            "entities": [{"type": "bot_command", "offset": 0, "length": 3}],
            "reply_to_message": {**message(), "chat": {"id": chat_id, "type": "supergroup"}},
        },
    }

    if named:
        update["message"]["text"] = "/bs @example_bot"
        del update["message"]["reply_to_message"]
    return update


class SourceFenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        await self.start()

    async def start(self) -> None:
        self.database = Database()
        self.addCleanup(self.database.connection.close)
        self.store = ReportStore(self.database)
        self.telegram = Telegram()
        self.tasks = ModelTasks(self.store, BOT_ID)
        await self.store.remember_message(BOT_ID, -100, 80, 22, NOW)

    async def dispatch(self, update: dict[str, object]) -> AppResponse:
        moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", MODELS)
        response = await moderator.process("application/json", json.dumps(update).encode())
        if moderator.background is not None:
            await moderator.background
        return response

    async def source_exists(self) -> bool:
        return bool(await self.store.matching_sources(frozenset({22})))

    async def pending_delete(self) -> SimpleNamespace:
        self.telegram.faults.add("deleteMessage")
        await self.dispatch({"update_id": 10, "message": message()})
        self.assertFalse(await self.source_exists())
        row = await self.database.prepare("SELECT * FROM model_tasks").first()
        assert row is not None
        self.assertEqual(row.phase, "delete")
        self.telegram.faults.clear()
        return row

    async def assert_no_escalation(self) -> None:
        names = [name for name, _ in self.telegram.calls]
        self.assertNotIn("banChatMember", names)
        self.assertNotIn("restrictChatMember", names)
        self.assertNotIn("deleteMessages", names)
        row = await self.database.prepare("SELECT history_removed FROM recent_messages WHERE message_id = 80").first()
        assert row is not None
        self.assertEqual(row.history_removed, 0)
        self.assertIn(80, self.telegram.messages)

    async def test_history_outage_preserves_provider_order(self) -> None:
        """user: Only a failed provider call can move a retry to a paid fallback."""
        models = (*MODELS, ModelConfig("https://fallback.invalid/decisions", "fallback", "test-key"))
        current = {**message(), "from": {"id": 22, "is_bot": False, "first_name": "Member"}}
        moderator = Moderator(CONFIG, self.telegram, self.store, "test_bot", models)
        update = json.dumps({"update_id": 10, "message": current}).encode()
        self.assertEqual((await moderator.process("application/json", update)).status, 200)
        assert moderator.background is not None
        await self.database.prepare("ALTER TABLE member_activity RENAME TO unavailable_activity").run()
        with self.assertRaises(EvidenceError):
            await moderator.background
        await self.database.prepare("ALTER TABLE unavailable_activity RENAME TO member_activity").run()
        self.assertNotIn("decisions", [name for name, _ in self.telegram.calls])
        self.telegram.faults.add("decisions")
        for due in (NOW + 60, NOW + 180):
            task = await self.tasks.claim(due)
            assert task is not None
            await self.tasks.run(task, self.telegram, CONFIG.bot_token, models, due)
            self.telegram.faults.clear()
        calls = [body["model"] for name, body in self.telegram.calls if name == "decisions"]
        self.assertEqual(calls, ["test", "fallback"])
        self.assertNotIn(81, self.telegram.messages)

    async def test_replayed_content_decision_only_retries_deletion(self) -> None:
        """user: Given a spam decision then a 429, When the update replays, Then it cannot ban or clean history."""
        pending = await self.pending_delete()
        await self.dispatch({"update_id": 10, "message": message()})
        await self.assert_no_escalation()
        with patch("time.time", return_value=pending.due_at):
            task = await self.tasks.claim(pending.due_at)
            assert task is not None
            await self.tasks.run(task, self.telegram, CONFIG.bot_token, MODELS, pending.due_at)
        self.assertNotIn(81, self.telegram.messages)
        await self.assert_no_escalation()

    async def test_new_content_event_does_not_escalate(self) -> None:
        """user: Given bot spam, When a new benign message arrives, Then history and membership stay intact."""
        await self.dispatch({"update_id": 10, "message": message()})
        self.assertFalse(await self.source_exists())
        self.assertNotIn(81, self.telegram.messages)
        await self.assert_no_escalation()
        self.telegram.probability = 0
        await self.dispatch({"update_id": 11, "message": message(82)})
        await self.assert_no_escalation()

    async def test_incomplete_allow_cannot_remove_newer_source_decision(self) -> None:
        """user: Given an interrupted allow, When newer authorized bs registers, Then the old allow is superseded."""
        self.telegram.faults.add("getChatMember")
        self.assertEqual((await self.dispatch(allow())).status, 503)
        row = await self.database.prepare("SELECT moderation_result FROM reports WHERE update_id = 10").first()
        assert row is not None
        self.assertEqual(row.moderation_result, ALLOW_REQUESTED)
        self.telegram.faults.clear()
        await self.dispatch(source_command())
        self.assertTrue(await self.source_exists())
        calls = len(self.telegram.calls)
        response = await self.dispatch(allow())
        self.assertTrue(await self.source_exists())
        self.assertTrue(response.needs_confirmation)
        names = [name for name, _ in self.telegram.calls[calls:]]
        self.assertNotIn("unbanChatMember", names)
        self.assertNotIn("restrictChatMember", names)
        row = await self.database.prepare("SELECT moderation_result FROM reports WHERE update_id = 10").first()
        assert row is not None
        self.assertNotEqual(row.moderation_result, ALLOWED)

    async def test_completed_allow_replay_preserves_newer_registration(self) -> None:
        """user: Given a completed allow, When newer bs registers and allow replays, Then the source stays."""
        self.assertEqual((await self.dispatch(allow())).status, 200)
        await self.dispatch(source_command())
        self.assertTrue(await self.source_exists())
        calls = len(self.telegram.calls)
        self.assertEqual((await self.dispatch(allow())).status, 200)
        self.assertTrue(await self.source_exists())
        self.assertNotIn("getChatMember", [name for name, _ in self.telegram.calls[calls:]])

    async def deletion_task(self) -> Task:
        payload: dict[str, object] = {"target": message(), "update_id": 10, "mute": True}
        await self.tasks.enqueue(-100, 81, NOW, payload, NOW)
        task = await self.tasks.claim(NOW)
        assert task is not None
        self.assertTrue(await self.tasks.finish(task, "delete", NOW, action=payload))
        deletion = await self.tasks.claim(NOW)
        assert deletion is not None
        return deletion

    async def benign_edit(self) -> None:
        self.telegram.probability = 0
        edited = {**message(), "text": "Ordinary conversation", "edit_date": NOW}
        await self.dispatch({"update_id": 11, "edited_message": edited})
        row = await self.database.prepare("SELECT phase, revision FROM model_tasks").first()
        assert row is not None
        self.assertEqual((row.phase, row.revision), ("done", 11))

    async def unfinished_allow(self, update_id: int, account: int = 22) -> None:
        """Leave the command waiting for a retry, so that only its stored fence can stop older work."""
        command = {**allow(), "update_id": update_id}
        command["message"] = {**message(90), "from": REPORTER, "text": f"/allow {account}", "entities": ALLOW_ENTITIES}
        self.telegram.faults.add("getChatMember")
        await self.dispatch(command)
        self.telegram.faults.clear()
        row = (
            await self.database.prepare("SELECT moderation_result FROM reports WHERE command_source_id = ?")
            .bind(account)
            .first()
        )
        assert row is not None
        self.assertEqual(row.moderation_result, ALLOW_REQUESTED)

    async def interrupt(
        self, update: dict[str, object], position: int, event: Callable[[], Awaitable[object]], step: str
    ) -> bool | None:
        """Commit the event just before one D1 read, and report whether the step still follows.

        None means that the step came before that read, so the event could not stop it.
        """
        await self.start()
        reads, calls_before = 0, None

        async def before_read() -> None:
            nonlocal reads, calls_before
            reads += 1
            if reads == position:
                self.database.before_read = None
                if step not in self.calls_since(0):
                    await event()
                    self.telegram.probability = 1
                    calls_before = len(self.telegram.calls)

        self.database.before_read = before_read
        await self.dispatch(update)
        if calls_before is None:
            self.assertIn(step, self.calls_since(0), "an uninterrupted delivery must reach the step")
            return None
        return not self.calls_since(calls_before).isdisjoint({step, *PUNISHMENTS})

    def calls_since(self, position: int) -> set[str]:
        return {name for name, _ in self.telegram.calls[position:]}

    async def assert_each_interruption(
        self, update: dict[str, object], event: Callable[[], Awaitable[object]], step: str, *, stops: bool
    ) -> None:
        for position in count(1):
            followed = await self.interrupt(update, position, event, step)
            if followed is None:
                self.assertGreater(position, 1)
                return
            self.assertEqual(followed, not stops, f"{step} after an event before D1 read {position}")

    async def test_only_a_newer_event_for_the_account_stops_a_message_task(self) -> None:
        """user: Given spam in progress, When an edit or allow lands before any read, Then only a newer one stops it."""
        spam: dict[str, object] = {"update_id": 10, "message": message()}
        await self.assert_each_interruption(spam, self.benign_edit, "deleteMessage", stops=True)
        for step in ("getChat", "decisions", "deleteMessage"):
            with self.subTest(step):
                await self.assert_each_interruption(spam, lambda: self.unfinished_allow(11), step, stops=True)
        member = {**message(), "from": {"id": 22, "is_bot": False, "first_name": "Member"}}
        with self.subTest("mute"):
            await self.assert_each_interruption(
                {"update_id": 10, "message": member},
                lambda: self.unfinished_allow(11),
                "restrictChatMember",
                stops=True,
            )
        for name, event in (
            ("older allow", lambda: self.unfinished_allow(9)),
            ("other account", lambda: self.unfinished_allow(11, account=33)),
            ("newer bs", lambda: self.dispatch(source_command(named=True))),
        ):
            with self.subTest(name):
                await self.assert_each_interruption(spam, event, "deleteMessage", stops=False)

    async def test_only_a_newer_allow_stops_a_join_task(self) -> None:
        """user: Given an advertising joiner, When an allow lands before any read, Then only a newer one stops a ban."""
        joiner = {"id": 22, "is_bot": False, "first_name": "Joiner"}
        notice = {key: value for key, value in message().items() if key != "text"} | {"new_chat_members": [joiner]}
        join: dict[str, object] = {"update_id": 10, "message": notice}
        for step in ("decisions", "banChatMember"):
            with self.subTest(step):
                await self.assert_each_interruption(join, lambda: self.unfinished_allow(11), step, stops=True)
        await self.assert_each_interruption(join, lambda: self.unfinished_allow(9), "banChatMember", stops=False)

    async def test_classification_stays_within_its_d1_budget(self) -> None:
        """operator: Given each D1 call can cross an ocean, When a message is classified, Then round trips stay few."""
        member = {**message(), "from": {"id": 22, "is_bot": False, "first_name": "Member"}}
        for name, probability, last_call, budget in (
            ("kept", 0, "decisions", 8),
            ("deleted and muted", 1, "restrictChatMember", 16),
        ):
            with self.subTest(name):
                await self.start()
                self.telegram.probability = probability
                self.database.round_trips = 0
                await self.dispatch({"update_id": 10, "message": member})
                self.assertEqual(self.telegram.calls[-1][0], last_call)
                self.assertLessEqual(self.database.round_trips, budget)

    async def test_edit_before_old_task_runs_prevents_deletion(self) -> None:
        """user: Given cancellation precedes stale task execution, When it runs, Then deletion is cancelled."""
        task = await self.deletion_task()
        await self.benign_edit()
        await self.tasks.run(task, self.telegram, CONFIG.bot_token, MODELS, NOW)
        self.assertFalse(await self.source_exists())
        self.assertIn(81, self.telegram.messages)
        await self.assert_no_escalation()

    async def test_allow_sql_fences_preserve_newer_bs_in_another_group(self) -> None:
        """user: Given a newer cross-group bs, When old recovery claims or completes, Then neither write wins."""
        await self.store.save((BOT_ID, 10), json.dumps(allow()), NOW, 0)
        await self.store.pin_command_source(BOT_ID, 10, 22)
        await self.store.request_allow(BOT_ID, 10)
        # A repeated registration must protect an already-listed source too.
        await self.store.add_source(22, bot_id=BOT_ID, update_id=9)
        await self.dispatch(source_command(chat_id=-200, named=True))
        self.assertFalse(await self.store.claim_access_recovery(BOT_ID, 10))
        await self.database.prepare("UPDATE reports SET moderation_result = 'unbanned' WHERE update_id = 10").run()
        self.assertFalse(await self.store.complete_allow(BOT_ID, 22, 10))
        self.assertTrue(await self.source_exists())

    async def test_bs_after_recovery_claim_prevents_external_restoration(self) -> None:
        """user: Given recovery is claimed, When a newer named bs completes, Then old recovery does not unban."""
        claim = self.store.claim_access_recovery

        async def register_after_claim(bot_id: int, update_id: int) -> bool:
            claimed = await claim(bot_id, update_id)
            self.assertTrue(claimed)
            self.assertEqual((await self.dispatch(source_command(chat_id=-200, named=True))).status, 200)
            return claimed

        self.telegram.status = "kicked"
        with patch.object(self.store, "claim_access_recovery", side_effect=register_after_claim):
            response = await self.dispatch(allow())
        self.assertTrue(response.needs_confirmation)
        self.assertTrue(await self.source_exists())
        self.assertNotIn("unbanChatMember", [name for name, _ in self.telegram.calls])
        self.assertEqual(self.telegram.status, "kicked")

    async def test_newer_other_group_allow_is_not_a_source_command(self) -> None:
        """user: Given another group's newer recovery, When old recovery runs, Then it is not a bs fence."""
        newer = allow()
        newer["update_id"] = 11
        newer_message = newer["message"]
        assert isinstance(newer_message, dict)
        newer_chat = newer_message["chat"]
        assert isinstance(newer_chat, dict)
        newer_chat["id"] = -200
        self.assertEqual((await self.dispatch(newer)).status, 200)
        response = await self.dispatch(allow())
        self.assertFalse(response.needs_confirmation)
        self.assertEqual(response.body, ALLOWED)

    async def test_expired_or_reclaimed_lease_cannot_delete(self) -> None:
        """user: Given expired or reclaimed ownership, When old deletion runs, Then it leaves the message."""
        task = await self.deletion_task()
        with patch("time.time", return_value=NOW + 30):
            await self.tasks.run(task, self.telegram, CONFIG.bot_token, MODELS, NOW + 30)
        self.assertIn(81, self.telegram.messages)
        await self.database.prepare("UPDATE model_tasks SET generation = generation + 1").run()
        await self.tasks.run(task, self.telegram, CONFIG.bot_token, MODELS, NOW)
        self.assertIn(81, self.telegram.messages)
        self.assertFalse(await self.source_exists())
        await self.assert_no_escalation()

    async def test_report_expiry_keeps_explicit_source(self) -> None:
        """user: Given an aged explicit registration, When evidence expires, Then the source remains."""
        await self.dispatch(source_command())
        await self.store.expire(NOW + RETENTION_SECONDS)
        self.assertTrue(await self.source_exists())
