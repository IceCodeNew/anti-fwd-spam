"""Classify message content with decision models without sending conversation history."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import logging
from http import HTTPMethod, HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .constants import (
    MAX_MODEL_ERROR_CODE_LENGTH,
    MAX_MODEL_RESPONSE_BYTES,
    MAX_PROFILE_BIO_BYTES,
    MAX_PROFILE_HANDLES,
    MAX_PROFILE_TEXT,
    MAX_TELEGRAM_ID,
    MODEL_CONTENT_FIELDS,
    MODEL_TIMEOUT_SECONDS,
    PUBLIC_PROFILE_HOSTS,
)
from .policy import display_name, reply_target
from .rules import INSTRUCTIONS, JOIN_PROFILE_INSTRUCTIONS, PROFILE_HANDLE_RE
from .telegram import MAX_STICKER_FILE_BYTES, TelegramError, call_method, download_file, read_bounded_response

if TYPE_CHECKING:
    from .telegram import Fetch


@dataclasses.dataclass(frozen=True)
class ModelConfig:
    """One configured endpoint; credentials stay out of repr and durable tasks."""

    url: str
    model: str
    api_key: str = dataclasses.field(repr=False)


def extract_profile_handles(bio: object) -> tuple[str, ...]:
    """Extract a few public Telegram handles from untrusted profile text."""
    if not isinstance(bio, str) or len(bio.encode()) > MAX_PROFILE_BIO_BYTES:
        return ()
    found: list[str] = []
    for match in PROFILE_HANDLE_RE.finditer(bio):
        handle = match.group(1).casefold()
        if handle not in found:
            found.append(handle)
    for token in bio.split():
        candidate = token.strip("()[]{}<>.,!?;\"'")
        parsed = urlsplit(candidate)
        if parsed.scheme != "https" or parsed.hostname not in PUBLIC_PROFILE_HOSTS:
            continue
        if parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment:
            continue
        parts = parsed.path.strip("/").split("/")
        if len(parts) != 1 or not PROFILE_HANDLE_RE.fullmatch("@" + parts[0]):
            continue
        handle = parts[0].casefold()
        if handle not in found:
            found.append(handle)
    return tuple(found[:MAX_PROFILE_HANDLES])


def _profile_text(value: object) -> str | None:
    return value[:MAX_PROFILE_TEXT] if isinstance(value, str) and value else None


async def public_profile(fetcher: Fetch, token: str, handle: str) -> dict[str, str] | None:
    """Fetch and sanitize one public group or channel profile."""
    try:
        profile = await call_method(fetcher, token, "getChat", {"chat_id": f"@{handle}"})
    except TelegramError:
        return None
    if not isinstance(profile, dict) or profile.get("type") not in {"group", "supergroup", "channel"}:
        return None
    identifier = profile.get("id")
    if type(identifier) is not int or not 0 > identifier >= -MAX_TELEGRAM_ID:
        return None
    names = profile.get("active_usernames", [])
    if not isinstance(names, list):
        names = []
    returned = [profile.get("username"), *names]
    if not any(isinstance(name, str) and name.casefold() == handle for name in returned):
        return None
    result = {"type": profile["type"]}
    for key in ("title", "username", "description"):
        value = _profile_text(profile.get(key))
        if value is not None:
            result[key] = value
    return result


def message_content(message: dict[str, object]) -> dict[str, object]:
    """Select current-message text and descriptors, excluding media identifiers and replies."""
    content: dict[str, object] = {"types": sorted(MODEL_CONTENT_FIELDS.intersection(message))}
    for field in ("text", "caption"):
        if field in message:
            content[field] = message[field]
    for field in ("entities", "caption_entities"):
        entities = message.get(field)
        if isinstance(entities, list):
            content[field] = [
                {key: entity[key] for key in ("type", "offset", "length", "url", "language") if key in entity}
                for entity in entities
                if isinstance(entity, dict)
            ]
    for field, keys in (
        ("sticker", ("emoji", "set_name")),
        ("game", ("title", "description", "text")),
        ("audio", ("title", "performer", "file_name")),
        ("document", ("file_name", "mime_type")),
        ("invoice", ("title", "description")),
        ("contact", ("first_name", "last_name")),
    ):
        value = message.get(field)
        if isinstance(value, dict):
            content[field] = {key: value[key] for key in keys if key in value}
    for field in ("rich_message", "checklist", "poll", "reply_markup"):
        if field in message:
            content[field] = _structured_text(message[field])
    return content


def _structured_text(value: object) -> list[str]:
    parts: list[str] = []
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, dict):
            for key, child in current.items():
                if key in {"text", "title", "question", "url", "latex", "code"} and isinstance(child, str):
                    parts.append(child)
            pending.extend(reversed(list(current.values())))
        elif isinstance(current, list):
            pending.extend(reversed(current))
    return parts


class ModelRetryError(Exception):
    """A failed request permits retry or fallback to an untried provider."""

    def __init__(self, *, retryable: bool = True) -> None:
        """Distinguish temporary failures from provider-specific permanent rejections."""
        super().__init__()
        self.retryable = retryable


def origin_name(origin: object) -> str | None:
    """Use the visible origin name without inferring an account identity."""
    if not isinstance(origin, dict):
        return None
    if origin.get("type") == "user" and isinstance(origin.get("sender_user"), dict):
        return display_name(origin["sender_user"])
    if origin.get("type") == "hidden_user":
        label = origin.get("sender_user_name")
        return label if isinstance(label, str) else None
    sending_chat = origin.get("sender_chat") if origin.get("type") == "chat" else origin.get("chat")
    if origin.get("type") in {"chat", "channel"} and isinstance(sending_chat, dict):
        title = sending_chat.get("title")
        return title if isinstance(title, str) else None
    return None


def reference_context(message: dict[str, object]) -> dict[str, object]:
    """Select one reply and quote without treating a compatibility user as a chat sender."""
    context: dict[str, object] = {}
    replied = reply_target(message)
    if replied is not None:
        context["reply"] = message_content(replied)
        context["reference_origin"] = "in_group"
        sending_chat = replied.get("sender_chat")
        replied_sender = replied.get("from") if not isinstance(sending_chat, dict) else None
        if isinstance(sending_chat, dict) and isinstance(sending_chat.get("title"), str):
            context["reply_nickname"] = sending_chat["title"]
        elif isinstance(replied_sender, dict):
            context["reply_nickname"] = display_name(replied_sender)
    external = message.get("external_reply")
    if isinstance(external, dict):
        context["external_reply"] = True
        context["reference_origin"] = "external"
        name = origin_name(external.get("origin"))
        if name is not None:
            context["reply_nickname"] = name
    quote = message.get("quote")
    if isinstance(quote, dict):
        context["quoted"] = True
        if isinstance(quote.get("text"), str):
            context["quoted_text"] = quote["text"][:1024]
    return context


def model_input(message: dict[str, object]) -> dict[str, object]:
    """Snapshot the sender and one bounded reply context without conversation history."""
    sender = message.get("from")
    if not isinstance(sender, dict):
        return {}
    state: dict[str, object] = {"nickname": display_name(sender), "message": message_content(message)}
    context = reference_context(message)
    if context:
        state["context"] = context
    contact = message.get("contact")
    if isinstance(contact, dict):
        state["contact"] = {"card_name": display_name(contact)}
    return state


def join_model_input(member: dict[str, object]) -> dict[str, object]:
    """Snapshot a joining account's bounded profile labels without inventing an authored message."""
    state: dict[str, object] = {"nickname": display_name(member)[:MAX_PROFILE_TEXT]}
    username = _profile_text(member.get("username"))
    if username is not None:
        state["username"] = username
    return state


def profile_ids(message: dict[str, object]) -> dict[str, int]:
    """Return only resolvable Telegram user IDs; never send these IDs to model providers."""
    identifiers: dict[str, int] = {}
    replied = reply_target(message)
    external = message.get("external_reply")
    origin = external.get("origin") if isinstance(external, dict) else None
    reference = None
    if isinstance(replied, dict) and not isinstance(replied.get("sender_chat"), dict):
        reference = replied.get("from")
    if reference is None and isinstance(origin, dict) and origin.get("type") == "user":
        reference = origin.get("sender_user")
    contact = message.get("contact")
    for field, candidate in (("reply", reference), ("contact", contact)):
        if not isinstance(candidate, dict) or candidate.get("is_bot") is True:
            continue
        identifier = candidate.get("user_id" if field == "contact" else "id")
        if type(identifier) is int and 0 < identifier <= MAX_TELEGRAM_ID:
            identifiers[field] = identifier
    return identifiers


async def user_profile(fetcher: Fetch, token: str, user_id: int) -> tuple[str | None, str | None]:
    """Fetch an available private-account nickname and biography."""
    try:
        profile = await call_method(fetcher, token, "getChat", {"chat_id": user_id})
    except TelegramError:
        logging.getLogger(__name__).warning("Profile lookup failed; classifying with unknown profile")
        return None, None
    if not isinstance(profile, dict) or profile.get("id") != user_id or profile.get("type") != "private":
        return None, None
    nickname = display_name(profile) if any(field in profile for field in ("first_name", "last_name")) else None
    biography = profile.get("bio", "")
    return nickname, biography if isinstance(biography, str) else None


def sticker_file_id(message: dict[str, object]) -> str | None:
    """Select the current static sticker or its still thumbnail for private retrieval."""
    sticker = message.get("sticker")
    if not isinstance(sticker, dict):
        return None
    source = sticker.get("thumbnail") if sticker.get("is_video") or sticker.get("is_animated") else sticker
    if not isinstance(source, dict):
        return None
    file_id = source.get("file_id")
    return file_id if isinstance(file_id, str) and file_id else None


async def sticker_image(fetcher: Fetch, token: str, file_id: object, *, deadline: float) -> str | None:
    """Read bounded still-image bytes before a deadline and label the attachment by its signature."""
    if not isinstance(file_id, str):
        return None
    data = await download_file(fetcher, token, file_id, MAX_STICKER_FILE_BYTES, deadline=deadline)
    if not data:
        return None
    if (
        data.startswith(b"RIFF")
        and data[8:12] == b"WEBP"
        and data[12:16] in {b"VP8 ", b"VP8L", b"VP8X"}
        and int.from_bytes(data[4:8], "little") == len(data) - 8
    ):
        subtype = "webp"
    elif data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        subtype = "jpeg"
    elif data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82"):
        subtype = "png"
    else:
        return None
    return f"data:image/{subtype};base64,{base64.b64encode(data).decode('ascii')}"


async def spam_probability(
    fetcher: Fetch, config: ModelConfig, state: dict[str, object], *, joining: bool = False, image: str | None = None
) -> float | None:
    """Score an ordinary message or joining profile, retaining the provider retry policy."""
    decisions = urlsplit(config.url).hostname != "openrouter.ai"
    headers = {"authorization": f"Bearer {config.api_key}", "content-type": "application/json"}
    instructions = JOIN_PROFILE_INSTRUCTIONS if joining else INSTRUCTIONS
    payload: dict[str, object] = {"model": config.model}
    if decisions:
        text = json.dumps(state, ensure_ascii=False)
        payload["questions"] = [{"name": "spam", "type": "predicate", "instructions": instructions}]
        if image and not joining:
            content = [{"type": "input_text", "text": text}, {"type": "input_image", "image_url": image}]
            payload["input"] = [{"role": "user", "content": content}]
        else:
            payload["input"] = text
    else:
        payload["questions"] = {"spam": {"type": "noul", "instructions": instructions}}
        if image and not joining:
            payload["state"] = [
                {"type": "text", "text": json.dumps(state, ensure_ascii=False)},
                {"type": "image_url", "image_url": {"url": image}},
            ]
        else:
            payload["state"] = state

    async def send_and_read() -> tuple[int, bytes]:
        response = await fetcher(
            config.url,
            method=HTTPMethod.POST,
            headers=headers,
            body=json.dumps(payload, ensure_ascii=False),
        )
        # Provider error bodies carry the machine-readable reason, so they are read within the same bound.
        return response.status, await read_bounded_response(response, MAX_MODEL_RESPONSE_BYTES, allow_error_status=True)

    provider = urlsplit(config.url).hostname
    try:
        status, body = await asyncio.wait_for(send_and_read(), timeout=MODEL_TIMEOUT_SECONDS)
    except Exception as error:
        # Workers fetch can raise JavaScript exceptions; callers must not log their secrets.
        logging.getLogger(__name__).warning("Model request failed: %s raised %s", provider, type(error).__name__)
        raise ModelRetryError from error
    if status != HTTPStatus.OK:
        retryable = (
            status in {HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS}
            or status >= HTTPStatus.INTERNAL_SERVER_ERROR
        )
        kind = "retryable" if retryable else "permanent"
        reason = _error_reason(body)
        detail = f" ({kind}: {reason})" if reason else f" ({kind})"
        logging.getLogger(__name__).warning("Model request failed: %s returned HTTP %d%s", provider, status, detail)
        raise ModelRetryError(retryable=retryable)
    probability = _decode_probability(body, decisions=decisions)
    if probability is None:
        logging.getLogger(__name__).warning("Model response rejected: %s returned no valid spam decision", provider)
    return probability


def _error_reason(body: bytes) -> str | None:
    """Extract a bounded provider error code without echoing untrusted response text."""
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    candidates = (error.get("code") if isinstance(error, dict) else None, payload.get("code"))
    for candidate in candidates:
        if isinstance(candidate, str) and 0 < len(candidate) <= MAX_MODEL_ERROR_CODE_LENGTH:
            return candidate
    return None


def _decode_probability(body: bytes, *, decisions: bool) -> float | None:
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    answers = payload.get("answers")
    if decisions and isinstance(answers, list) and len(answers) == 1:
        answer = answers[0]
    elif not decisions and isinstance(answers, dict):
        answer = answers.get("spam")
    else:
        return None
    answer_type = "predicate" if decisions else "noul"
    if (
        not isinstance(answer, dict)
        or answer.get("type") != answer_type
        or (decisions and answer.get("name") != "spam")
    ):
        return None
    probability = answer.get("probability" if decisions else "noul")
    if type(probability) in (int, float) and 0 <= probability <= 1:
        return float(probability)
    return None
