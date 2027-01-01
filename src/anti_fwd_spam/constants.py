"""Static data shared by policy, moderation, and model classification.

This module has no application imports; changing a value here must not create
an import cycle between policy parsing and model classification.
"""

from __future__ import annotations

MODEL_TIMEOUT_SECONDS = 8

MAX_STICKER_TITLE = 64
MAX_REVIEW_STICKERS = 200
MAX_STICKER_SET_BYTES = 524_288

MAX_MODEL_RESPONSE_BYTES = 65_536

# Provider error codes are short identifiers; a longer value is untrusted text and is not logged.
MAX_MODEL_ERROR_CODE_LENGTH = 64

SPAM_THRESHOLD = 0.90
ESTABLISHED_SPAM_THRESHOLD = 0.95

MODEL_PROVIDERS = {
    "EXPERIENTIAL_API_KEY": ("https://api.experientiallabs.ai/v1/decisions", "gpt-6-luna-decisions:free"),
    "OPENAI_API_KEY": ("https://api.openai.com/v1/decisions", "gpt-6-luna"),
    "OPENROUTER_API_KEY": ("https://openrouter.ai/api/alpha/decisions", "openai/gpt-6-luna-decisions"),
    "AI_GATEWAY_API_KEY": ("https://ai-gateway.vercel.sh/v1/decisions", "openai/gpt-6-luna-decisions"),
}

MEDIA_FIELDS = frozenset(
    [
        "animation",
        "audio",
        "document",
        "live_photo",
        "paid_media",
        "photo",
        "sticker",
        "story",
        "video",
        "video_note",
        "voice",
    ],
)

MODEL_CONTENT_FIELDS = MEDIA_FIELDS | frozenset(
    {
        "text",
        "caption",
        "rich_message",
        "checklist",
        "poll",
        "dice",
        "game",
        "contact",
        "location",
        "venue",
        "invoice",
        "giveaway",
    }
)

PUBLIC_PROFILE_HOSTS = frozenset({"t.me", "telegram.me"})

MAX_PROFILE_HANDLES = 3

# Each signature candidate costs up to two Bot API calls before the webhook answers.
MAX_SIGNATURE_CANDIDATES = 4

MAX_PROFILE_BIO_BYTES = 4096

MAX_PROFILE_TEXT = 512

MAX_TELEGRAM_ID = (1 << 52) - 1

MAX_CONFIG_LENGTH = 4_096

MAX_SECRET_LENGTH = 256

MAX_ID_ENTRIES = 500

TOKEN_PART_COUNT = 2

GROUP_CHAT_TYPES = frozenset({"group", "supergroup"})

SUPPORTED_CHAT_TYPES = GROUP_CHAT_TYPES | {"private", "channel"}

SUPPORTED_FORWARD_ORIGINS = frozenset({"user", "hidden_user", "chat", "channel"})
