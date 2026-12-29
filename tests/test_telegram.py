from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from typing import TYPE_CHECKING

from anti_fwd_spam.telegram import DeleteOutcome, delete_message, read_bounded_response

if TYPE_CHECKING:
    import builtins


class ClockLoop(asyncio.SelectorEventLoop):
    now = 0.0

    def time(self) -> float:
        return self.now

    def advance(self) -> None:
        self.now += 8


class DeadlineTests(unittest.TestCase):
    def test_user_retries_a_stalled_request_or_response(self) -> None:
        """user: Given Telegram stalls, When eight seconds elapse, Then delivery can retry and the wait is cancelled."""
        for stall_body in (False, True):
            with self.subTest(stall_body=stall_body), asyncio.Runner(loop_factory=ClockLoop) as runner:
                runner.run(self.check_deadline(stall_body=stall_body))

    async def check_deadline(self, *, stall_body: bool) -> None:
        loop = asyncio.get_running_loop()
        assert isinstance(loop, ClockLoop)
        cancelled = asyncio.Event()

        async def stall() -> bytes:
            loop.call_soon(loop.advance)
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
            return b""

        class Response:
            status = 200

            async def bytes(self) -> builtins.bytes:
                return await stall()

        async def fetcher(url, *, method, headers, body: str | None = None, **_: object) -> Response:
            if not stall_body:
                await stall()
            return Response()

        self.assertIs(await delete_message(fetcher, "123:token", -1, 1), DeleteOutcome.RETRYABLE_FAILURE)
        self.assertTrue(cancelled.is_set())


class ResponseBodyTests(unittest.IsolatedAsyncioTestCase):
    async def test_operator_reads_error_bodies_only_when_requested(self) -> None:
        """operator: Given a non-200 response, When read, Then the body is skipped unless the caller opts in."""

        class Response:
            status = 403

            def __init__(self) -> None:
                self.cancelled = False
                self.sent = False
                self.body = self

            def getReader(self) -> Response:  # noqa: N802 - Match the JavaScript stream API.
                return self

            async def read(self) -> SimpleNamespace:
                if self.sent:
                    return SimpleNamespace(done=True)
                self.sent = True
                return SimpleNamespace(done=False, value=SimpleNamespace(byteLength=2, to_bytes=lambda: b"{}"))

            async def cancel(self) -> None:
                self.cancelled = True

            async def releaseLock(self) -> None:  # noqa: N802 - Match the JavaScript stream API.
                pass

            async def bytes(self) -> builtins.bytes:
                return b"{}"

        for allow_error_status, expected in ((False, b""), (True, b"{}")):
            with self.subTest(allow_error_status=allow_error_status):
                response = Response()
                body = await read_bounded_response(response, 64, allow_error_status=allow_error_status)
                self.assertEqual(body, expected)
                self.assertEqual(response.cancelled, not expected)
