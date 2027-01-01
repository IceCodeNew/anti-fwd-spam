"""Read one Telegram sticker set scoped to retained review evidence."""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import TYPE_CHECKING, NamedTuple

from .constants import MAX_REVIEW_STICKERS, MAX_STICKER_TITLE
from .model import sticker_file_id, sticker_image
from .policy import normalize_sticker_set, sticker_set_name
from .telegram import TELEGRAM_TIMEOUT_SECONDS, TelegramError, call_method

if TYPE_CHECKING:
    from .evidence import PendingReview
    from .telegram import Fetch


class StickerSet(NamedTuple):
    """Keep Telegram file handles private to this request."""

    title: str
    files: list[str | None]
    version: str


def review_set_name(review: PendingReview | None) -> str | None:
    """Match pending and retained listed samples, ignoring command and reply metadata."""
    if review is None or not review.payload_json:
        return None
    try:
        payload = json.loads(review.payload_json)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    kind = payload.get("kind", "report")
    if kind not in ("report", "dm_sample") or (
        review.resolved_at is not None and (kind != "report" or not review.outcome)
    ):
        return None
    message = payload
    for key in ("target", "state", "message"):
        message = message.get(key)
        if not isinstance(message, dict):
            return None
    return sticker_set_name(message)


def _still(item: object, name: str) -> tuple[str | None, str | None]:
    if not isinstance(item, dict) or normalize_sticker_set(item.get("set_name", name)) != name:
        return None, None
    if any(type(item.get(key)) is not bool for key in ("is_animated", "is_video")):
        return None, None
    handle = sticker_file_id({"sticker": item})
    if not handle or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", handle):
        return None, None
    source = item["thumbnail"] if item["is_animated"] or item["is_video"] else item
    identity = source.get("file_unique_id")
    return handle, identity if isinstance(identity, str) and identity else handle


async def _load(fetcher: Fetch, token: str, name: str) -> StickerSet | None:
    try:
        result = await call_method(fetcher, token, "getStickerSet", {"name": name})
    except (TelegramError, ValueError, RecursionError):
        return None
    if not isinstance(result, dict) or normalize_sticker_set(result.get("name")) != name:
        return None
    title, items = result.get("title"), result.get("stickers")
    if (
        not isinstance(title, str)
        or not title.strip()
        or len(title) > MAX_STICKER_TITLE
        or token in title
        or "api.telegram.org/" in title.lower()
        or re.search(r"[\x00-\x1f\ud800-\udfff]", title)
    ):
        return None
    if not isinstance(items, list) or not 0 < len(items) <= MAX_REVIEW_STICKERS:
        return None
    files = [_still(item, name) for item in items]
    snapshot = json.dumps([name, title, [identity for _, identity in files]])
    version = hashlib.sha256(snapshot.encode()).hexdigest()
    return StickerSet(title, [handle for handle, _ in files], version)


async def read_stickers(
    fetcher: Fetch, token: str, name: str, index: int | None, version: str | None
) -> tuple[int, dict[str, object]]:
    """Serve a manifest or one version-checked still, with no retries or fan-out."""
    deadline = time.time() + TELEGRAM_TIMEOUT_SECONDS
    stickers = await _load(fetcher, token, name)
    if stickers is None:
        return 503, {"error": "sticker set unavailable"}
    if index is None:
        return 200, {
            "title": stickers.title,
            "total": len(stickers.files),
            "version": stickers.version,
            "missing": [i for i, handle in enumerate(stickers.files) if handle is None],
        }
    if version != stickers.version:
        return 409, {"error": "sticker set changed"}
    if not 0 <= index < len(stickers.files):
        return 400, {"error": "invalid sticker index"}
    image = await sticker_image(fetcher, token, stickers.files[index], deadline=deadline)
    if not image:
        return 503, {"error": "sticker image unavailable", "index": index}
    return 200, {"index": index, "version": version, "image": image}
