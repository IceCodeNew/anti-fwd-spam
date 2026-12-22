# Deployment setup

Deploy the bot to Cloudflare Workers + D1 and connect Telegram's webhook. Start with a disposable test supergroup.

## Prerequisites

Install Git and [`mise`](https://mise.jdx.dev/getting-started.html), create a [Cloudflare account](https://dash.cloudflare.com/sign-up), and use Bash (WSL on Windows):

```bash
git clone https://github.com/IceCodeNew/anti-fwd-spam.git
cd anti-fwd-spam
mise trust && mise install
mise exec -- uv sync --locked
mise exec -- npm ci --ignore-scripts
mise exec -- uv run pywrangler login
```

## Telegram bot and permissions

1. Create a bot via [@BotFather](https://t.me/BotFather) and save its token and username.
2. Disable Group Privacy Mode; enable [Bot-to-Bot Communication Mode](https://core.telegram.org/api/bots/bot-to-bot) if the bot must moderate other bots.
3. Add the bot as a supergroup administrator with permission to delete messages and restrict members (for channel comments, use the linked discussion group).

## D1 database

Create the database and set `d1_databases[].database_id` in `wrangler.jsonc` (keep binding `REPORTS` and the scheduled trigger):

```bash
mise exec -- uv run pywrangler d1 create anti-fwd-spam-reports
mise exec -- uv run pywrangler d1 migrations apply anti-fwd-spam-reports --remote
```

## Worker secrets

`REPORTER_IDS` is a comma-separated list of trusted user and sender-chat IDs (empty disables trusted reports and `/bs`, while supergroup admins retain local `/ban` and `/allow`). To find your user ID, message the bot privately and inspect updates (keep output private):

```bash
read -rsp 'Bot token: ' BOT_TOKEN; printf '\n'
curl --silent --show-error --fail-with-body "https://api.telegram.org/bot${BOT_TOKEN}/getUpdates"
```

Save required secrets:

```bash
mise exec -- uv run pywrangler secret put BOT_USERNAME
mise exec -- uv run pywrangler secret put REPORTER_IDS
printf '%s' "$BOT_TOKEN" | mise exec -- uv run pywrangler secret put BOT_TOKEN
TELEGRAM_WEBHOOK_SECRET="$(mise exec -- python -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf '%s' "$TELEGRAM_WEBHOOK_SECRET" | mise exec -- uv run pywrangler secret put TELEGRAM_WEBHOOK_SECRET
```

## Optional external review of unlisted reports

Set a random `REVIEW_SECRET` (same generation method as `TELEGRAM_WEBHOOK_SECRET`) to enable `GET /reviews/pending`, `POST /reviews/resolve`, `GET /reviews/samples`, and `GET /reviews/instructions` via `X-Review-Secret` (otherwise all return 404):

```bash
mise exec -- uv run pywrangler secret put REVIEW_SECRET
```

See [Operations](operations.md#external-review-of-unlisted-reports) for the review workflow and required interactive smoke test.

## Optional model provider

Set any supported GPT-6 Luna Decisions key (`MODEL_PROVIDERS` in [`src/anti_fwd_spam/constants.py`](../src/anti_fwd_spam/constants.py)) to enable semantic classification; missing keys are skipped, and unsupported keys are ignored:

| Priority | Platform | Worker secret |
| --- | --- | --- |
| 1 | Experiential | `EXPERIENTIAL_API_KEY` |
| 2 | OpenAI (official) | `OPENAI_API_KEY` |
| 3 | OpenRouter | `OPENROUTER_API_KEY` |
| 4 | Vercel AI Gateway | `AI_GATEWAY_API_KEY` |

```bash
mise exec -- uv run pywrangler secret put EXPERIENTIAL_API_KEY
```

### Failover and costs

Additional keys are fallbacks for transport/HTTP errors only (shared budget of 4 total attempts via `RETRY_DELAYS` in [`src/anti_fwd_spam/tasks.py`](../src/anti_fwd_spam/tasks.py); never extra votes or score shopping). Experiential's `gpt-6-luna-decisions:free` stops with HTTP 429 when its free allowance is exhausted ([policy](https://platform.experientiallabs.ai/llms.txt)), after which failover can invoke configured paid providers—omit paid keys if you do not want paid failover. Stickers submit still image bytes (≤1 MiB). See [behavior contract](behavior.md#model-classification) for wire and decision boundaries.

## Deploy and register the webhook

```bash
mise exec -- uv run pywrangler deploy
read -rp 'Worker HTTPS URL: ' WORKER_URL
curl --silent --show-error --fail-with-body \
  "https://api.telegram.org/bot${BOT_TOKEN}/setWebhook" \
  --data-urlencode "url=${WORKER_URL%/}/webhook" \
  --data-urlencode "secret_token=${TELEGRAM_WEBHOOK_SECRET}" \
  --data-urlencode 'allowed_updates=["message","edited_message"]'
unset TELEGRAM_WEBHOOK_SECRET
```

Confirm `"ok":true,"result":true`. One bot token supports one active webhook.

## First verification

Apply all D1 migrations before deploying new code. In a test supergroup, verify: authorized report, source message, ordinary message, join-profile check, `/ban` on a join notice, `/allow` recovery, admin protection, and a lettered promotional sticker. Clean up test blacklist rows afterward; see [Operations](operations.md).
