"""Call Telegram moderation APIs with bounded waits and classified failures."""

from __future__ import annotations

import asyncio
import json
import re
import time
from enum import Enum, auto
from functools import partial
from http import HTTPMethod, HTTPStatus
from typing import TYPE_CHECKING, Protocol

from .constants import MAX_STICKER_SET_BYTES

if TYPE_CHECKING:
    import builtins
    from collections.abc import Awaitable

TELEGRAM_TIMEOUT_SECONDS = 8
MAX_TELEGRAM_RESPONSE_BYTES = 65_536
MAX_STICKER_FILE_BYTES = 1_048_576

# Bot file paths are local identifiers; a URL, fragment or traversal means a refused response.
PATH_SEGMENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")


class DeleteOutcome(Enum):
    """The application's actionable result of a deleteMessage call."""

    DELETED = auto()
    ALREADY_ABSENT = auto()
    RETRYABLE_FAILURE = auto()
    PERMANENT_FAILURE = auto()


class TelegramResponse(Protocol):
    """The response surface consumed from the Workers fetch API."""

    @property
    def status(self) -> int:
        """Return the HTTP status without requiring a writable attribute."""
        ...

    async def bytes(self) -> builtins.bytes:
        """Return the complete response body."""
        ...


class Fetch(Protocol):
    """The subset of the Workers fetch callable used by this application."""

    def __call__(
        self,
        url: str,
        /,
        *,
        method: HTTPMethod,
        headers: dict[str, str],
        body: str | None = None,
        redirect: str | None = None,
    ) -> Awaitable[TelegramResponse]:
        """Issue one asynchronous HTTP request."""
        ...


async def read_bounded_stream(response: TelegramResponse, maximum: int, *, allow_error_status: bool = False) -> bytes:
    """Read a Workers response stream, cancelling before copying an oversized chunk."""
    stream = getattr(response, "body", None)
    if stream is None:
        return b""
    reader = stream.getReader()
    data = bytearray()
    done = False
    try:
        if response.status != HTTPStatus.OK and not allow_error_status:
            return b""
        while True:
            result = await reader.read()
            done = bool(result.done)
            if done:
                return bytes(data)
            if len(data) + result.value.byteLength > maximum:
                return b""
            data.extend(result.value.to_bytes())
    finally:
        try:
            if not done:
                await reader.cancel()
        finally:
            reader.releaseLock()


async def read_bounded_response(response: TelegramResponse, maximum: int, *, allow_error_status: bool = False) -> bytes:
    """Read a response within a size limit, rejecting an oversized declared length first."""
    headers = getattr(response, "headers", None)
    length = headers.get("content-length") if headers is not None else None
    if length:
        try:
            if int(length) > maximum:
                return b""
        except ValueError:
            pass
    return await read_bounded_stream(response, maximum, allow_error_status=allow_error_status)


class TelegramError(Exception):
    """A Bot API failure, without credentials or remote response contents."""

    def __init__(
        self, *, retryable: bool, rejected: bool = False, code: int | None = None, description: str = ""
    ) -> None:
        """Distinguish explicit rejection from an uncertain remote outcome."""
        super().__init__("Telegram request failed")
        self.retryable = retryable
        self.rejected = rejected
        self.code = code
        self.description = description


async def _request(
    fetcher: Fetch,
    token: str,
    method: str,
    parameters: dict[str, object],
) -> tuple[int, bytes]:
    maximum = MAX_STICKER_SET_BYTES if method == "getStickerSet" else MAX_TELEGRAM_RESPONSE_BYTES

    async def send_and_read() -> tuple[int, bytes]:
        bounded = method in {"getFile", "getStickerSet"}
        send = partial(fetcher, redirect="manual") if bounded else fetcher
        response = await send(
            f"https://api.telegram.org/bot{token}/{method}",
            method=HTTPMethod.POST,
            headers={"content-type": "application/json"},
            body=json.dumps(parameters, separators=(",", ":")),
        )
        if bounded:
            return response.status, await read_bounded_response(response, maximum)
        return response.status, await response.bytes()

    try:
        status, body = await asyncio.wait_for(send_and_read(), timeout=TELEGRAM_TIMEOUT_SECONDS)
    except Exception as error:
        # Workers fetch can raise a JavaScript exception rather than OSError.
        raise TelegramError(retryable=True) from error
    if len(body) > maximum:
        raise TelegramError(retryable=True)
    return status, body


async def call_method(fetcher: Fetch, token: str, method: str, parameters: dict[str, object]) -> object:
    """Call a Bot API method, validate its success envelope and classify failures."""
    status, body = await _request(fetcher, token, method, parameters)
    payload = _decode_response(body)
    code = payload.get("error_code") if payload else None
    rejected = (
        status < HTTPStatus.INTERNAL_SERVER_ERROR
        and payload is not None
        and payload.get("ok") is False
        and type(code) is int
        and HTTPStatus.BAD_REQUEST <= code < HTTPStatus.INTERNAL_SERVER_ERROR
    )
    if _temporary(status):
        raise TelegramError(retryable=True, rejected=rejected)
    if payload is None or not isinstance(payload.get("ok"), bool):
        # An unreadable 4xx body still means that Telegram refused the request.
        refused = HTTPStatus.BAD_REQUEST <= status < HTTPStatus.INTERNAL_SERVER_ERROR
        raise TelegramError(retryable=not refused, rejected=refused)
    if payload["ok"] is True:
        if HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES and "result" in payload:
            return payload["result"]
        raise TelegramError(retryable=True)
    description = payload.get("description")
    raise TelegramError(
        retryable=type(code) is not int or _temporary(code),
        rejected=rejected,
        code=code if type(code) is int else None,
        description=description if isinstance(description, str) else "",
    )


async def download_file(
    fetcher: Fetch,
    token: str,
    file_id: str,
    maximum: int,
    *,
    deadline: float,
) -> bytes | None:
    """Fetch at most one bot file before a deadline, without exposing its credential-bearing URL."""
    remaining = min(TELEGRAM_TIMEOUT_SECONDS, deadline - time.time())
    if remaining <= 0:
        return None

    async def fetch() -> bytes:
        metadata = await call_method(fetcher, token, "getFile", {"file_id": file_id})
        if not isinstance(metadata, dict):
            return b""
        path = metadata.get("file_path")
        if not isinstance(path, str) or not all(PATH_SEGMENT.fullmatch(part) for part in path.split("/")):
            return b""
        size = metadata.get("file_size")
        if type(size) is int and size > maximum:
            return b""
        response = await fetcher(
            f"https://api.telegram.org/file/bot{token}/{path}",
            method=HTTPMethod.GET,
            headers={},
            redirect="manual",
        )
        return await read_bounded_response(response, maximum)

    try:
        data = await asyncio.wait_for(fetch(), timeout=remaining)
    except Exception:  # noqa: BLE001 - Workers transport can raise arbitrary JavaScript errors.
        return None
    return data if 0 < len(data) <= maximum else None


async def delete_message(fetcher: Fetch, token: str, chat_id: int, message_id: int) -> DeleteOutcome:
    """Delete one message and classify the outcome that moderation can act on."""
    try:
        result = await call_method(fetcher, token, "deleteMessage", {"chat_id": chat_id, "message_id": message_id})
    except TelegramError as error:
        if error.retryable:
            return DeleteOutcome.RETRYABLE_FAILURE
        if error.code == HTTPStatus.BAD_REQUEST and "message to delete not found" in error.description.casefold():
            return DeleteOutcome.ALREADY_ABSENT
        return DeleteOutcome.PERMANENT_FAILURE
    return DeleteOutcome.DELETED if result is True else DeleteOutcome.RETRYABLE_FAILURE


def _temporary(status: int) -> bool:
    return (
        status in {HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS}
        or status >= HTTPStatus.INTERNAL_SERVER_ERROR
    )


def _decode_response(body: bytes) -> dict[str, object] | None:
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload
