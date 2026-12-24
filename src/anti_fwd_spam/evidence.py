"""Persist report evidence, moderation progress, review entries, and blacklists in D1."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Generator

RETENTION_SECONDS = 3 * 24 * 60 * 60
# This deletion window also delays activity credit against farming; retention changes require behavior review.
MESSAGE_WINDOW_SECONDS = 48 * 60 * 60
DELETE_BATCH_SIZE = 100
BANNED = "banned"
BAN_FAILED = "ban failed"
ALLOW_REQUESTED = "allow requested"
ACCESS_RECOVERING = "access recovering"
UNBANNED = "unbanned"
ALLOWED = "allowed"
ALLOW_MARKERS = (ALLOW_REQUESTED, ACCESS_RECOVERING, UNBANNED, ALLOWED)


class EvidenceError(Exception):
    """Evidence was not durably saved; moderation must not proceed."""


@contextmanager
def storage_errors() -> Generator[None]:
    """Raise EvidenceError for all D1 failures, including JavaScript exceptions."""
    try:
        yield
    except Exception as error:
        raise EvidenceError from error


@dataclass(frozen=True, slots=True)
class StoredReport:
    """Track target moderation independently of final report cleanup."""

    status: int | None
    body: str
    moderation_result: str | None
    ban_claimed: bool
    local_ban: bool
    received_at: int


@dataclass(frozen=True, slots=True)
class PendingReview:
    """One report in the review store: queued, or a resolved sample kept for rule learning."""

    update_id: int
    chat_id: int
    target_message_id: int
    target_sender_id: int | None
    reporter_id: int | None
    payload_json: str
    created_at: int
    resolved_at: int | None = None
    outcome: str | None = None


class ReportStore:
    """Use the Worker D1 binding without exposing report contents in logs."""

    def __init__(self, database: Any) -> None:  # noqa: ANN401 - D1 is an untyped JavaScript proxy.
        """Bind the request's D1 database."""
        self.database = database

    async def _first(self, sql: str, *params: object) -> object:
        with storage_errors():
            return await self.database.prepare(sql).bind(*params).first()

    async def _run(self, sql: str, *params: object) -> None:
        with storage_errors():
            await self.database.prepare(sql).bind(*params).run()

    async def _exists(self, sql: str, *params: object) -> bool:
        return (await self._first(sql, *params)) is not None

    async def _all(self, sql: str, *params: object) -> list[Any]:
        with storage_errors():
            return list((await self.database.prepare(sql).bind(*params).all()).results)

    async def _first_int(self, sql: str, column: str, *params: object) -> int | None:
        row = await self._first(sql, *params)
        value = getattr(row, column, None) if row is not None else None
        return int(value) if value is not None else None

    async def _first_str(self, sql: str, column: str, *params: object) -> str | None:
        row = await self._first(sql, *params)
        value = getattr(row, column, None) if row is not None else None
        return str(value) if value is not None else None

    async def command_source(self, bot_id: int, update_id: int) -> int | None:
        """Keep retries bound to the originally resolved account after username changes."""
        return await self._first_int(
            "SELECT command_source_id FROM reports WHERE bot_id = ? AND update_id = ? AND subject_id = 0",
            "command_source_id",
            bot_id,
            update_id,
        )

    async def pin_command_source(self, bot_id: int, update_id: int, source_id: int) -> None:
        """Save the first resolution before any source or membership changes."""
        await self._run(
            "UPDATE reports SET command_source_id = ? WHERE bot_id = ? AND update_id = ? "
            "AND subject_id = 0 AND command_source_id IS NULL",
            source_id,
            bot_id,
            update_id,
        )

    async def request_allow(self, bot_id: int, update_id: int) -> None:
        """Publish an account fence without resetting confirmed unban or completion progress."""
        await self._run(
            "UPDATE reports SET moderation_result = ? WHERE bot_id = ? AND update_id = ? "
            "AND subject_id = 0 AND command_source_id IS NOT NULL AND moderation_result IS NULL",
            ALLOW_REQUESTED,
            bot_id,
            update_id,
        )

    async def claim_access_recovery(self, bot_id: int, update_id: int) -> bool:
        """Claim one permission-changing request before calling Telegram; uncertain success is not retried."""
        return await self._exists(
            "UPDATE reports SET moderation_result = ? WHERE bot_id = ? AND update_id = ? AND subject_id = 0 "
            "AND moderation_result = ? AND response_status IS NULL AND NOT EXISTS "
            "(SELECT 1 FROM reports AS s WHERE s.bot_id = reports.bot_id AND s.subject_id = 0 "
            "AND s.command_source_id = reports.command_source_id AND s.update_id > reports.update_id "
            "AND (s.moderation_result IS NULL OR s.moderation_result NOT IN (?, ?, ?, ?))) "
            "AND NOT EXISTS (SELECT 1 FROM automatic_mutes AS m WHERE m.bot_id = reports.bot_id "
            "AND m.chat_id = json_extract(reports.raw_update, '$.message.chat.id') "
            "AND m.user_id = reports.command_source_id AND m.update_id > reports.update_id) "
            "AND NOT EXISTS (SELECT 1 FROM reports AS newer WHERE newer.bot_id = reports.bot_id "
            "AND newer.subject_id = 0 AND newer.command_source_id = reports.command_source_id "
            "AND newer.update_id > reports.update_id "
            "AND json_extract(newer.raw_update, '$.message.chat.id') = "
            "json_extract(reports.raw_update, '$.message.chat.id') "
            "AND newer.moderation_result IN (?, ?, ?, ?)) RETURNING bot_id",
            ACCESS_RECOVERING,
            bot_id,
            update_id,
            ALLOW_REQUESTED,
            *ALLOW_MARKERS,
            *ALLOW_MARKERS,
        )

    async def release_access_recovery(self, bot_id: int, update_id: int) -> None:
        """Retry only an explicitly rejected recovery, never a request with an unknown outcome."""
        await self._run(
            "UPDATE reports SET moderation_result = ? WHERE bot_id = ? AND update_id = ? "
            "AND subject_id = 0 AND moderation_result = ? AND response_status IS NULL",
            ALLOW_REQUESTED,
            bot_id,
            update_id,
            ACCESS_RECOVERING,
        )

    async def later_mute(self, bot_id: int, identifier: int, chat_id: int, update_id: int) -> bool:
        """Preserve a newer issued mute, including one waiting for Telegram confirmation."""
        return await self._exists(
            "SELECT 1 FROM automatic_mutes WHERE bot_id = ? AND chat_id = ? AND user_id = ? AND update_id > ? LIMIT 1",
            bot_id,
            chat_id,
            identifier,
            update_id,
        )

    async def confirm_unban(self, bot_id: int, update_id: int) -> None:
        """Checkpoint Telegram success before attempting any atomic blacklist removal."""
        await self._run(
            "UPDATE reports SET moderation_result = ? WHERE bot_id = ? AND update_id = ? "
            "AND subject_id = 0 AND moderation_result = ?",
            UNBANNED,
            bot_id,
            update_id,
            ACCESS_RECOVERING,
        )

    async def newer_allow(
        self, bot_id: int, identifier: int, event_update_id: int | None, *, chat_id: int | None = None
    ) -> int | None:
        """Read the newest retained command fence for an older or legacy event."""
        return await self._first_int(
            "SELECT update_id FROM reports WHERE bot_id = ? AND subject_id = 0 "
            "AND command_source_id = ? AND moderation_result IN (?, ?, ?, ?) "
            "AND (? IS NULL OR update_id > ?) "
            "AND (? IS NULL OR json_extract(raw_update, '$.message.chat.id') = ?) "
            "ORDER BY update_id DESC LIMIT 1",
            "update_id",
            bot_id,
            identifier,
            *ALLOW_MARKERS,
            event_update_id,
            event_update_id,
            chat_id,
            chat_id,
        )

    async def later_confirmed_ban(self, bot_id: int, identifier: int, chat_id: int, update_id: int) -> bool:
        """Preserve later confirmed bans when compensating an older in-flight request."""
        return await self._exists(
            "SELECT 1 FROM reports WHERE bot_id = ? AND update_id > ? "
            "AND COALESCE(json_extract(raw_update, '$.message.chat.id'), "
            "json_extract(raw_update, '$.edited_message.chat.id')) = ? "
            "AND (subject_id = ? OR (subject_id = 0 AND COALESCE("
            "json_extract(raw_update, '$.message.reply_to_message.from.id'), "
            "json_extract(raw_update, '$.edited_message.reply_to_message.from.id'), "
            "json_extract(raw_update, '$.message.from.id'), "
            "json_extract(raw_update, '$.edited_message.from.id')) = ?)) "
            "AND (ban_claimed = 1 OR moderation_result = ? OR moderation_result LIKE '%; banned') LIMIT 1",
            bot_id,
            update_id,
            chat_id,
            identifier,
            identifier,
            BANNED,
        )

    async def complete_allow(
        self, bot_id: int, identifier: int, update_id: int, *, remove_blacklist: bool = True
    ) -> bool:
        """Atomically finish an allow only while this confirmed unban is still the latest account decision."""
        key = (bot_id, update_id)
        with storage_errors():
            statements = [
                self.database.prepare(
                    "UPDATE reports SET moderation_result = ? WHERE bot_id = ? AND update_id = ? "
                    "AND subject_id = 0 AND moderation_result = ? AND response_status IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM reports AS n WHERE n.bot_id = ? AND n.update_id > ? AND "
                    "((n.command_source_id = ? AND (n.moderation_result IS NULL "
                    "OR n.moderation_result NOT IN (?, ?, ?, ?))) OR "
                    "((n.subject_id = ? OR (n.subject_id = 0 AND "
                    "COALESCE(json_extract(n.raw_update, '$.message.reply_to_message.from.id'), "
                    "json_extract(n.raw_update, '$.edited_message.reply_to_message.from.id')) = ?)) "
                    "AND (n.local_ban = 0 OR json_extract(n.raw_update, '$.message.chat.id') = "
                    "json_extract(reports.raw_update, '$.message.chat.id')) "
                    "AND (n.ban_claimed = 1 OR n.moderation_result = ? OR n.moderation_result LIKE '%; banned')))) "
                    "AND NOT EXISTS (SELECT 1 FROM automatic_mutes AS m WHERE m.bot_id = reports.bot_id "
                    "AND m.chat_id = json_extract(reports.raw_update, '$.message.chat.id') "
                    "AND m.user_id = reports.command_source_id AND m.update_id > reports.update_id) "
                    "AND NOT EXISTS (SELECT 1 FROM reports AS newer WHERE newer.bot_id = reports.bot_id "
                    "AND newer.subject_id = 0 AND newer.command_source_id = reports.command_source_id "
                    "AND newer.update_id > reports.update_id "
                    "AND json_extract(newer.raw_update, '$.message.chat.id') = "
                    "json_extract(reports.raw_update, '$.message.chat.id') "
                    "AND newer.moderation_result IN (?, ?, ?, ?))"
                ).bind(
                    ALLOWED,
                    *key,
                    UNBANNED,
                    *key,
                    identifier,
                    *ALLOW_MARKERS,
                    identifier,
                    identifier,
                    BANNED,
                    *ALLOW_MARKERS,
                ),
            ]
            if remove_blacklist:
                statements += [
                    self.database.prepare(
                        "DELETE FROM blacklisted_users WHERE bot_id = ? AND user_id = ? AND EXISTS "
                        "(SELECT 1 FROM reports WHERE bot_id = ? AND update_id = ? AND subject_id = 0 "
                        "AND moderation_result = ? AND response_status IS NULL)"
                    ).bind(bot_id, identifier, *key, ALLOWED),
                    self.database.prepare(
                        "DELETE FROM blacklisted_sources WHERE source_id = ? AND EXISTS "
                        "(SELECT 1 FROM reports WHERE bot_id = ? AND update_id = ? AND subject_id = 0 "
                        "AND moderation_result = ? AND response_status IS NULL)"
                    ).bind(identifier, *key, ALLOWED),
                ]
            statements += [
                self.database.prepare(
                    "UPDATE model_tasks SET phase = 'done', input_json = NULL, generation = generation + 1, "
                    "lease_until = 0 WHERE bot_id = ? AND json_extract(input_json, '$.target.from.id') = ? "
                    "AND (json_extract(input_json, '$.update_id') IS NULL "
                    "OR json_extract(input_json, '$.update_id') < ?) AND EXISTS "
                    "(SELECT 1 FROM reports WHERE bot_id = ? AND update_id = ? AND subject_id = 0 "
                    "AND moderation_result = ? AND response_status IS NULL)"
                ).bind(bot_id, identifier, update_id, *key, ALLOWED),
                self.database.prepare(
                    "UPDATE reports SET response_status = 200, response_body = ? "
                    "WHERE bot_id = ? AND update_id = ? AND subject_id = 0 AND moderation_result = ? "
                    "AND response_status IS NULL"
                ).bind(ALLOWED, *key, ALLOWED),
            ]
            await self.database.batch(statements)
        status = await self._first_int(
            "SELECT response_status FROM reports WHERE bot_id = ? AND update_id = ? AND subject_id = 0",
            "response_status",
            *key,
        )
        return status == HTTPStatus.OK

    async def add_source(self, source_id: int, *, bot_id: int, update_id: int) -> None:
        """Persist a source once unless a newer allow command fenced this registration."""
        await self._run(
            "INSERT INTO blacklisted_sources (source_id) SELECT ? WHERE NOT EXISTS "
            "(SELECT 1 FROM reports WHERE bot_id = ? AND subject_id = 0 AND command_source_id = ? "
            "AND moderation_result IN (?, ?, ?, ?) AND update_id > ?) ON CONFLICT DO NOTHING",
            source_id,
            bot_id,
            source_id,
            *ALLOW_MARKERS,
            update_id,
        )

    async def later_source(self, bot_id: int, identifier: int, update_id: int) -> bool:
        """Preserve a newer pinned source command, including one issued in another group."""
        return await self._exists(
            "SELECT 1 FROM reports WHERE bot_id = ? AND subject_id = 0 AND command_source_id = ? "
            "AND update_id > ? AND (moderation_result IS NULL OR moderation_result NOT IN (?, ?, ?, ?)) LIMIT 1",
            bot_id,
            identifier,
            update_id,
            *ALLOW_MARKERS,
        )

    async def matching_sources(self, source_ids: frozenset[int]) -> tuple[int, ...]:
        """Look up only the message's explicit source IDs using the primary key."""
        rows = await self._all(
            "SELECT source_id FROM blacklisted_sources "
            "WHERE source_id IN (SELECT value FROM json_each(?)) ORDER BY source_id",
            json.dumps(sorted(source_ids)),
        )
        return tuple(int(row.source_id) for row in rows)

    async def add_sticker(self, bot_id: int, identity: str, now: int, *, whole_set: bool = False) -> None:
        """Retain a whole set or one sticker for this bot, independently of report expiry."""
        sql = (
            "INSERT INTO blacklisted_sticker_sets (bot_id, set_name, added_at) VALUES (?, ?, ?) "
            "ON CONFLICT(bot_id, set_name) DO NOTHING"
            if whole_set
            else "INSERT INTO blacklisted_stickers (bot_id, file_unique_id, added_at) VALUES (?, ?, ?) "
            "ON CONFLICT(bot_id, file_unique_id) DO NOTHING"
        )
        await self._run(sql, bot_id, identity, now)

    async def is_sticker_blacklisted(self, bot_id: int, identity: str, *, whole_set: bool = False) -> bool:
        """Query one set name or case-sensitive sticker ID through its composite primary key."""
        sql = (
            "SELECT 1 FROM blacklisted_sticker_sets WHERE bot_id = ? AND set_name = ?"
            if whole_set
            else "SELECT 1 FROM blacklisted_stickers WHERE bot_id = ? AND file_unique_id = ?"
        )
        return await self._exists(sql, bot_id, identity)

    async def add_mention_handle(self, bot_id: int, handle: str, now: int) -> None:
        """Retain one lowercase mention handle for this bot, independently of report expiry."""
        await self._run(
            "INSERT INTO blacklisted_mention_handles (bot_id, handle, added_at) VALUES (?, ?, ?) "
            "ON CONFLICT(bot_id, handle) DO NOTHING",
            bot_id,
            handle,
            now,
        )

    async def add_signature_handles(self, bot_id: int, chat_id: int, handles: frozenset[str], now: int) -> None:
        """Retain handles named by a campaign signature for the chat where the campaign appeared."""
        await self._run(
            "INSERT OR IGNORE INTO signature_mention_handles (bot_id, chat_id, handle, added_at) "
            "SELECT ?, ?, value, ? FROM json_each(?)",
            bot_id,
            chat_id,
            now,
            json.dumps(sorted(handles)),
        )

    async def has_mention_handle(self, bot_id: int, chat_id: int, handles: frozenset[str]) -> bool:
        """Look up the message's authored handles in the /bs list and this chat's signature list."""
        listed = json.dumps(sorted(handles))
        return await self._exists(
            "SELECT 1 FROM blacklisted_mention_handles "
            "WHERE bot_id = ? AND handle IN (SELECT value FROM json_each(?)) "
            "UNION ALL SELECT 1 FROM signature_mention_handles "
            "WHERE bot_id = ? AND chat_id = ? AND handle IN (SELECT value FROM json_each(?)) LIMIT 1",
            bot_id,
            listed,
            bot_id,
            chat_id,
            listed,
        )

    async def blacklisted_username(self, bot_id: int, username: str) -> tuple[int, ...]:
        """Read up to two retained matches so an ambiguous name cannot fall back to public lookup."""
        rows = await self._all(
            "SELECT user_id FROM blacklisted_users WHERE bot_id = ? AND username = ? COLLATE NOCASE LIMIT 2",
            bot_id,
            username,
        )
        return tuple(int(row.user_id) for row in rows)

    async def blacklist_user(
        self, bot_id: int, user_id: int, now: int, *, update_id: int | None = None, username: str | None = None
    ) -> None:
        """Check for concurrent scope reductions and newer allows at the point of insertion."""
        await self._run(
            "INSERT INTO blacklisted_users (bot_id, user_id, added_at, username) SELECT ?, ?, ?, ? "
            "WHERE NOT EXISTS (SELECT 1 FROM reports WHERE bot_id = ? AND update_id = ? "
            "AND subject_id = ? AND local_ban = 1) "
            "AND NOT EXISTS (SELECT 1 FROM reports WHERE bot_id = ? AND subject_id = 0 "
            "AND command_source_id = ? AND moderation_result IN (?, ?, ?, ?) "
            "AND (? IS NULL OR update_id > ?)) ON CONFLICT(bot_id, user_id) DO UPDATE "
            "SET username = COALESCE(excluded.username, blacklisted_users.username)",
            bot_id,
            user_id,
            now,
            username,
            bot_id,
            update_id,
            user_id,
            bot_id,
            user_id,
            *ALLOW_MARKERS,
            update_id,
            update_id,
        )

    async def is_blacklisted(self, bot_id: int, user_id: int) -> bool:
        """Match a sender against this bot's retained account blacklist."""
        return await self._exists("SELECT 1 FROM blacklisted_users WHERE bot_id = ? AND user_id = ?", bot_id, user_id)

    async def claim_mute(self, target: tuple[int, int, int], now: int, *, user_id: int, update_id: int | None) -> bool:
        """Claim a message once, including edits delivered under a different update ID."""
        return await self._exists(
            "INSERT INTO automatic_mutes (bot_id, chat_id, message_id, expires_at, user_id, update_id) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(bot_id, chat_id, message_id) DO NOTHING RETURNING bot_id",
            *target,
            now + RETENTION_SECONDS,
            user_id,
            update_id,
        )

    async def release_mute(self, bot_id: int, chat_id: int, message_id: int) -> None:
        """Allow retry when no restriction was sent or Telegram explicitly rejected it temporarily."""
        await self._run(
            "DELETE FROM automatic_mutes WHERE bot_id = ? AND chat_id = ? AND message_id = ?",
            bot_id,
            chat_id,
            message_id,
        )

    async def is_established(self, bot_id: int, chat_id: int, user_id: int) -> bool:
        """Require ten naturally matured observations for this bot, group and member."""
        return await self._exists(
            "SELECT 1 FROM member_activity WHERE bot_id = ? AND chat_id = ? AND user_id = ? AND matured_count >= 10",
            bot_id,
            chat_id,
            user_id,
        )

    async def remember_message(  # noqa: PLR0913 - Message identity, original age and eligibility are independent inputs.
        self,
        bot_id: int,
        chat_id: int,
        message_id: int,
        sender_id: int,
        sent_at: int,
        *,
        activity_eligible: bool = False,
    ) -> None:
        """Index identifiers only; edits and redelivery cannot refresh age or upgrade activity eligibility."""
        await self._run(
            "INSERT INTO recent_messages (bot_id, chat_id, message_id, sender_id, sent_at, activity_eligible) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(bot_id, chat_id, message_id) DO NOTHING",
            bot_id,
            chat_id,
            message_id,
            sender_id,
            sent_at,
            int(activity_eligible),
        )

    async def invalidate_activity(self, bot_id: int, chat_id: int, message_id: int) -> None:
        """Disqualify a moderated message without allowing retries or edits to restore its credit."""
        await self._run(
            "UPDATE recent_messages SET activity_eligible = 0 WHERE bot_id = ? AND chat_id = ? AND message_id = ?",
            bot_id,
            chat_id,
            message_id,
        )

    async def recent_messages(
        self, bot_id: int, chat_id: int, sender_id: int, before_message_id: int, now: int
    ) -> list[int]:
        """Select a recent pre-report batch plus one row to detect remaining work."""
        rows = await self._all(
            "SELECT message_id FROM recent_messages WHERE bot_id = ? AND chat_id = ? AND sender_id = ? "
            "AND message_id < ? AND sent_at > ? AND history_removed = 0 ORDER BY message_id LIMIT ?",
            bot_id,
            chat_id,
            sender_id,
            before_message_id,
            now - MESSAGE_WINDOW_SECONDS,
            DELETE_BATCH_SIZE + 1,
        )
        return [int(row.message_id) for row in rows]

    async def forget_messages(self, bot_id: int, chat_id: int, message_ids: list[int]) -> None:
        """Mark confirmed history removals without discarding their replay-deduplication identities."""
        await self._run(
            "UPDATE recent_messages SET activity_eligible = 0, history_removed = 1 "
            "WHERE bot_id = ? AND chat_id = ? AND message_id IN (SELECT value FROM json_each(?))",
            bot_id,
            chat_id,
            json.dumps(message_ids),
        )

    async def save(
        self, report_key: tuple[int, int], raw_json: str, now: int, subject_id: int, *, local_ban: bool = False
    ) -> StoredReport:
        """Insert immutable evidence once and read durable processing progress."""
        bot_id, update_id = report_key
        await self._run(
            "INSERT INTO reports (bot_id, update_id, subject_id, received_at, expires_at, raw_update, local_ban) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(bot_id, update_id, subject_id) DO UPDATE SET local_ban = 1 "
            "WHERE excluded.local_ban = 1 AND reports.local_ban = 0 AND reports.response_status IS NULL "
            "AND reports.ban_claimed = 0 AND reports.moderation_result IS NULL",
            bot_id,
            update_id,
            subject_id,
            now,
            now + RETENTION_SECONDS,
            raw_json,
            int(local_ban),
        )
        with storage_errors():
            row = await (
                self.database.prepare(
                    "SELECT response_status, response_body, moderation_result, ban_claimed, local_ban, received_at "
                    "FROM reports WHERE bot_id = ? AND update_id = ? AND subject_id = ?"
                )
                .bind(bot_id, update_id, subject_id)
                .first()
            )
        return StoredReport(
            int(row.response_status) if row.response_status is not None else None,
            str(row.response_body or ""),
            str(row.moderation_result) if row.moderation_result is not None else None,
            bool(row.ban_claimed),
            bool(row.local_ban),
            int(row.received_at),
        )

    async def enqueue_review(self, bot_id: int, review: PendingReview) -> bool:
        """Return whether this delivery created the review."""
        return await self._exists(
            "INSERT INTO pending_reviews (bot_id, update_id, chat_id, target_message_id, target_sender_id, "
            "reporter_id, payload_json, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(bot_id, update_id) DO NOTHING RETURNING bot_id",
            bot_id,
            review.update_id,
            review.chat_id,
            review.target_message_id,
            review.target_sender_id,
            review.reporter_id,
            review.payload_json,
            review.created_at,
            review.created_at + RETENTION_SECONDS,
        )

    async def enqueue_unlisted_sample(
        self, bot_id: int, review: PendingReview, *, per_submitter: int, total: int
    ) -> bool:
        """Queue an unlisted submitter's sample only while both pending limits have room."""
        # One statement checks and inserts, so concurrent deliveries cannot exceed the limits.
        # CASE fixes the evaluation order: json_extract fails on the empty payload of a resolved row.
        return await self._exists(
            "INSERT INTO pending_reviews (bot_id, update_id, chat_id, target_message_id, target_sender_id, "
            "reporter_id, payload_json, created_at, expires_at) SELECT ?, ?, ?, ?, ?, ?, ?, ?, ? "
            "WHERE (SELECT COUNT(*) < ? AND COALESCE(SUM(reporter_id = ?), 0) < ? FROM pending_reviews "
            "WHERE bot_id = ? AND resolved_at IS NULL AND expires_at > ? "
            "AND CASE WHEN resolved_at IS NULL THEN json_extract(payload_json, '$.submitter') END = 'unlisted') "
            "ON CONFLICT(bot_id, update_id) DO NOTHING RETURNING bot_id",
            bot_id,
            review.update_id,
            review.chat_id,
            review.target_message_id,
            review.target_sender_id,
            review.reporter_id,
            review.payload_json,
            review.created_at,
            review.created_at + RETENTION_SECONDS,
            total,
            review.reporter_id,
            per_submitter,
            bot_id,
            review.created_at,
        )

    async def update_review_payload(self, bot_id: int, update_id: int, payload_json: str) -> bool:
        """Replace one still-unresolved review's payload; a recorded verdict wins over a late enrichment."""
        return await self._exists(
            "UPDATE pending_reviews SET payload_json = ? WHERE bot_id = ? AND update_id = ? "
            "AND resolved_at IS NULL RETURNING bot_id",
            payload_json,
            bot_id,
            update_id,
        )

    async def pending_reviews(self, bot_id: int, now: int, limit: int) -> list[PendingReview]:
        """List unresolved, unexpired reviews oldest first for an external reviewer."""
        rows = await self._all(
            "SELECT update_id, chat_id, target_message_id, target_sender_id, reporter_id, "
            "payload_json, created_at, resolved_at, outcome FROM pending_reviews "
            "WHERE bot_id = ? AND resolved_at IS NULL AND expires_at > ? ORDER BY created_at, update_id LIMIT ?",
            bot_id,
            now,
            limit,
        )
        return [_pending_review(row) for row in rows]

    async def review(self, bot_id: int, update_id: int, now: int) -> PendingReview | None:
        """Expired reviews must be inaccessible even when scheduled cleanup falls behind."""
        row = await self._first(
            "SELECT update_id, chat_id, target_message_id, target_sender_id, reporter_id, "
            "payload_json, created_at, resolved_at, outcome FROM pending_reviews "
            "WHERE bot_id = ? AND update_id = ? AND expires_at > ?",
            bot_id,
            update_id,
            now,
        )
        return _pending_review(row) if row is not None else None

    async def report_json(self, bot_id: int, update_id: int) -> str | None:
        """Read one stored report update so a review verdict can replay it as a listed report."""
        return await self._first_str(
            "SELECT raw_update FROM reports WHERE bot_id = ? AND update_id = ? AND subject_id = 0",
            "raw_update",
            bot_id,
            update_id,
        )

    async def resolve_review(self, bot_id: int, update_id: int, *, verdict: str, outcome: str, now: int) -> bool:
        """Record the first verdict for a queued review and clear its stored target payload."""
        return await self._exists(
            "UPDATE pending_reviews SET resolved_at = ?, verdict = ?, outcome = ?, payload_json = '' "
            "WHERE bot_id = ? AND update_id = ? AND resolved_at IS NULL RETURNING bot_id",
            now,
            verdict,
            outcome,
            bot_id,
            update_id,
        )

    async def record_review_sample(self, bot_id: int, review: PendingReview) -> None:
        """Record one listed reporter's acted report as a resolved sample for rule learning."""
        await self._run(
            "INSERT INTO pending_reviews (bot_id, update_id, chat_id, target_message_id, target_sender_id, "
            "reporter_id, payload_json, created_at, expires_at, resolved_at, verdict, outcome) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'spam', ?) ON CONFLICT(bot_id, update_id) DO NOTHING",
            bot_id,
            review.update_id,
            review.chat_id,
            review.target_message_id,
            review.target_sender_id,
            review.reporter_id,
            review.payload_json,
            review.created_at,
            review.created_at + RETENTION_SECONDS,
            review.created_at,
            review.outcome,
        )

    async def review_samples(
        self, bot_id: int, now: int, limit: int, *, after_update_id: int = -1
    ) -> list[PendingReview]:
        """List resolved samples that kept their payload, oldest first, for rule learning."""
        rows = await self._all(
            "SELECT update_id, chat_id, target_message_id, target_sender_id, reporter_id, "
            "payload_json, created_at, resolved_at, outcome FROM pending_reviews "
            "WHERE bot_id = ? AND resolved_at IS NOT NULL AND payload_json != '' AND expires_at > ? "
            "AND update_id > ? ORDER BY update_id LIMIT ?",
            bot_id,
            now,
            after_update_id,
            limit,
        )
        return [_pending_review(row) for row in rows]

    async def claim_ban(self, bot_id: int, update_id: int, subject_id: int) -> bool:
        """Allow only one delivery to issue a destructive Telegram request."""
        return await self._exists(
            "UPDATE reports SET ban_claimed = 1 WHERE bot_id = ? AND update_id = ? AND subject_id = ? "
            "AND ban_claimed = 0 AND moderation_result IS NULL AND response_status IS NULL RETURNING bot_id",
            bot_id,
            update_id,
            subject_id,
        )

    async def release_ban(self, bot_id: int, update_id: int, subject_id: int) -> None:
        """Permit retries only when Telegram explicitly rejected the ban."""
        await self._run(
            "UPDATE reports SET ban_claimed = 0 WHERE bot_id = ? AND update_id = ? AND subject_id = ?",
            bot_id,
            update_id,
            subject_id,
        )

    async def remember_moderation(self, bot_id: int, update_id: int, body: str, subject_id: int) -> None:
        """Save a ban outcome as incomplete progress, or save a confirmed target-removal result."""
        await self._run(
            "UPDATE reports SET moderation_result = ? WHERE bot_id = ? AND update_id = ? AND subject_id = ? "
            "AND (moderation_result IS NULL OR moderation_result IN (?, ?))",
            body,
            bot_id,
            update_id,
            subject_id,
            BANNED,
            BAN_FAILED,
        )

    async def finish(self, bot_id: int, update_id: int, status: int, body: str, subject_id: int) -> None:
        """Record an outcome without overwriting a concurrent completion."""
        await self._run(
            "UPDATE reports SET response_status = ?, response_body = ? "
            "WHERE bot_id = ? AND update_id = ? AND subject_id = ? AND response_status IS NULL",
            status if status == HTTPStatus.OK else None,
            body,
            bot_id,
            update_id,
            subject_id,
        )

    async def expire(self, now: int) -> None:
        """Delete expired evidence and message identifiers in bounded indexed batches."""
        cutoff = now - MESSAGE_WINDOW_SECONDS
        # Credit and removal use the same bounded selection; either both commit or neither does.
        await self.database.batch(
            [
                self.database.prepare(
                    "WITH expired AS (SELECT bot_id, chat_id, sender_id, activity_eligible FROM recent_messages "
                    "WHERE rowid IN (SELECT rowid FROM recent_messages WHERE sent_at <= ? "
                    "ORDER BY sent_at, rowid LIMIT 1000)) "
                    "INSERT INTO member_activity (bot_id, chat_id, user_id, matured_count) "
                    "SELECT bot_id, chat_id, sender_id, MIN(10, COUNT(*)) FROM expired "
                    "WHERE activity_eligible = 1 GROUP BY bot_id, chat_id, sender_id "
                    "ON CONFLICT(bot_id, chat_id, user_id) DO UPDATE "
                    "SET matured_count = MIN(10, member_activity.matured_count + excluded.matured_count)",
                ).bind(cutoff),
                self.database.prepare(
                    "DELETE FROM recent_messages WHERE rowid IN "
                    "(SELECT rowid FROM recent_messages WHERE sent_at <= ? ORDER BY sent_at, rowid LIMIT 1000)",
                ).bind(cutoff),
            ],
        )
        for sql in (
            (
                "DELETE FROM automatic_mutes WHERE rowid IN "
                "(SELECT rowid FROM automatic_mutes WHERE expires_at <= ? ORDER BY expires_at LIMIT 1000)"
            ),
            (
                "DELETE FROM reports WHERE rowid IN "
                "(SELECT rowid FROM reports WHERE expires_at <= ? ORDER BY expires_at LIMIT 1000)"
            ),
            (
                "DELETE FROM pending_reviews WHERE rowid IN "
                "(SELECT rowid FROM pending_reviews WHERE expires_at <= ? ORDER BY expires_at LIMIT 1000)"
            ),
        ):
            await self.database.prepare(sql).bind(now).run()


def _pending_review(row: Any) -> PendingReview:  # noqa: ANN401 - D1 rows are untyped JavaScript proxies.
    """Convert one pending_reviews row into its typed form."""
    return PendingReview(
        update_id=int(row.update_id),
        chat_id=int(row.chat_id),
        target_message_id=int(row.target_message_id),
        target_sender_id=int(row.target_sender_id) if row.target_sender_id is not None else None,
        reporter_id=int(row.reporter_id) if row.reporter_id is not None else None,
        payload_json=str(row.payload_json),
        created_at=int(row.created_at),
        resolved_at=int(row.resolved_at) if row.resolved_at is not None else None,
        outcome=str(row.outcome) if row.outcome is not None else None,
    )
