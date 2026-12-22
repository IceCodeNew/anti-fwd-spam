# Deployment setup

This guide deploys the bot to Cloudflare Workers, creates its D1 database, saves secrets, and registers the Telegram webhook. Use a disposable test supergroup first.

## Prerequisites

Install Git and [`mise`](https://mise.jdx.dev/getting-started.html), create a [Cloudflare account](https://dash.cloudflare.com/sign-up), and run the following commands in Bash (use WSL on Windows):

```bash
git clone https://github.com/IceCodeNew/anti-fwd-spam.git
cd anti-fwd-spam
mise trust && mise install
mise exec -- uv sync --locked
mise exec -- npm ci --ignore-scripts
mise exec -- uv run pywrangler login
```

## Telegram bot and permissions

1. Send `/newbot` to [@BotFather](https://t.me/BotFather) and save the bot token and username.
2. Disable Group Privacy Mode. If the bot must moderate messages from other bots, also enable [Bot-to-Bot Communication Mode](https://core.telegram.org/api/bots/bot-to-bot).
3. Add the bot to your test supergroup as an administrator with permission to delete messages and restrict members. For channel comments, add it to the channel's linked discussion group.

## D1 database

1. Create the D1 database:

   ```bash
   mise exec -- uv run pywrangler d1 create anti-fwd-spam-reports
   ```

2. Copy the returned database ID into `d1_databases[].database_id` in `wrangler.jsonc`. Keep the `REPORTS` binding name and the scheduled trigger.
3. Apply all migrations before deploying Worker code:

   ```bash
   mise exec -- uv run pywrangler d1 migrations apply anti-fwd-spam-reports --remote
   ```

## Worker secrets

`REPORTER_IDS` is a comma-separated list of trusted user IDs and sender-chat IDs. Leaving `REPORTER_IDS` empty disables trusted reports and `/bs`, while supergroup owners and administrators keep local `/ban` and `/allow`.

1. Message the new bot privately, then fetch your numeric user ID. Do not publish the output because it contains member information:

   ```bash
   read -rsp 'Bot token: ' BOT_TOKEN; printf '\n'
   curl --silent --show-error --fail-with-body "https://api.telegram.org/bot${BOT_TOKEN}/getUpdates"
   ```

2. Save the required Worker secrets (keep `BOT_TOKEN` in the current shell only until webhook registration finishes):

   ```bash
   mise exec -- uv run pywrangler secret put BOT_USERNAME
   mise exec -- uv run pywrangler secret put REPORTER_IDS
   printf '%s' "$BOT_TOKEN" | mise exec -- uv run pywrangler secret put BOT_TOKEN
   TELEGRAM_WEBHOOK_SECRET="$(mise exec -- python -c 'import secrets; print(secrets.token_urlsafe(32))')"
   printf '%s' "$TELEGRAM_WEBHOOK_SECRET" | mise exec -- uv run pywrangler secret put TELEGRAM_WEBHOOK_SECRET
   ```

## Optional external review of unlisted reports

Set a random `REVIEW_SECRET` (generated the same way as `TELEGRAM_WEBHOOK_SECRET`) to enable the four `X-Review-Secret` endpoints (`/reviews/pending`, `/reviews/resolve`, `/reviews/samples`, and `/reviews/instructions`). Without this secret, all four paths return HTTP 404.

```bash
mise exec -- uv run pywrangler secret put REVIEW_SECRET
```

Share the secret only with the external reviewer, then run the [interactive smoke test](operations.md#external-review-of-unlisted-reports) before scheduling unattended review.

## Optional model provider

Set any supported GPT-6 Luna Decisions secret to enable semantic classification. `MODEL_PROVIDERS` in [`src/anti_fwd_spam/constants.py`](../src/anti_fwd_spam/constants.py) defines the key names, endpoints, model IDs, and priority order; unset or unsupported keys are skipped.

| Priority | Platform | Worker secret |
| --- | --- | --- |
| 1 | Experiential | `EXPERIENTIAL_API_KEY` |
| 2 | OpenAI (official) | `OPENAI_API_KEY` |
| 3 | OpenRouter | `OPENROUTER_API_KEY` |
| 4 | Vercel AI Gateway | `AI_GATEWAY_API_KEY` |

For example, to enable the first route:

```bash
mise exec -- uv run pywrangler secret put EXPERIENTIAL_API_KEY
```

### Failover and costs

Additional configured keys act only as fallbacks for transport and HTTP errors within the shared 4-attempt budget (`RETRY_DELAYS` in [`src/anti_fwd_spam/tasks.py`](../src/anti_fwd_spam/tasks.py)); see [Model classification](behavior.md#model-classification) for wire and decision rules.

The Experiential route (`gpt-6-luna-decisions:free`) stops with HTTP 429 when its free allowance runs out ([policy](https://platform.experientiallabs.ai/llms.txt)). If you also configure a paid provider secret, failover can incur charges; omit paid secrets when you do not want paid failover. Stickers that reach classification submit still image bytes (up to `MAX_STICKER_FILE_BYTES` in [`src/anti_fwd_spam/telegram.py`](../src/anti_fwd_spam/telegram.py)), so review image pricing and privacy terms before enabling a provider.

## Deploy and register the webhook

1. Deploy the Worker:

   ```bash
   mise exec -- uv run pywrangler deploy
   ```

2. Register `/webhook` on Telegram (one bot token supports one active webhook):

   ```bash
   read -rp 'Worker HTTPS URL: ' WORKER_URL
   curl --silent --show-error --fail-with-body \
     "https://api.telegram.org/bot${BOT_TOKEN}/setWebhook" \
     --data-urlencode "url=${WORKER_URL%/}/webhook" \
     --data-urlencode "secret_token=${TELEGRAM_WEBHOOK_SECRET}" \
     --data-urlencode 'allowed_updates=["message","edited_message"]'
   unset TELEGRAM_WEBHOOK_SECRET BOT_TOKEN
   ```

   Confirm that Telegram returns `"ok":true` and `"result":true`.

## First verification

In a disposable test supergroup, verify an authorized report, a registered source message, an ordinary message, a join-profile check, `/ban` on a join notice, `/allow` recovery, administrator protection, and a lettered promotional sticker. Remove test blacklist rows afterward as described in [Operations](operations.md#false-positives-and-restrictions).
