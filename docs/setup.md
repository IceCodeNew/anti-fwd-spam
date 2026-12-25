# Deployment setup

Deploy the bot to Cloudflare Workers, create its D1 database, save secrets, and register the Telegram webhook. Use a disposable test supergroup first.

## Prerequisites

Install Git and [`mise`](https://mise.jdx.dev/getting-started.html), create a [Cloudflare account](https://dash.cloudflare.com/sign-up), and run the setup commands in Bash (use WSL on Windows):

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
2. Disable Group Privacy Mode. To moderate messages from other bots, also enable [Bot-to-Bot Communication Mode](https://core.telegram.org/api/bots/bot-to-bot).
3. Add the bot to your test supergroup as an administrator with permission to delete messages and restrict members. For channel comments, add it to the channel's linked discussion group.

## D1 database

1. Create the D1 database:

   ```bash
   mise exec -- uv run pywrangler d1 create anti-fwd-spam-reports
   ```

2. Copy the returned database ID into `d1_databases[].database_id` in [`wrangler.jsonc`](../wrangler.jsonc). Keep the `REPORTS` binding name and the scheduled trigger.
3. Print the region of the D1 primary, and set `placement.region` in [`wrangler.jsonc`](../wrangler.jsonc) to a [cloud region](https://developers.cloudflare.com/workers/configuration/placement/#list-supported-regions) near it. The checked-in value fits a primary in `WNAM`:

   ```bash
   mise exec -- uv run pywrangler d1 info anti-fwd-spam-reports
   ```

4. Apply all migrations before deploying Worker code:

   ```bash
   mise exec -- uv run pywrangler d1 migrations apply anti-fwd-spam-reports --remote
   ```

## Worker secrets

`REPORTER_IDS` is a comma-separated list of trusted user IDs and sender-chat IDs; leaving it empty disables listed reports and `/bs` while keeping supergroup admin `/ban` and `/allow` ([authorization contract](behavior.md#scope-and-authorization)).

1. Message the new bot privately, then fetch your numeric user ID. Do not publish the output because it contains member data:

   ```bash
   read -rsp 'Bot token: ' BOT_TOKEN; printf '\n'
   curl --silent --show-error --fail-with-body "https://api.telegram.org/bot${BOT_TOKEN}/getUpdates"
   ```

2. Save the required secrets (keep `BOT_TOKEN` in this shell only until webhook registration finishes):

   ```bash
   mise exec -- uv run pywrangler secret put BOT_USERNAME
   mise exec -- uv run pywrangler secret put REPORTER_IDS
   printf '%s' "$BOT_TOKEN" | mise exec -- uv run pywrangler secret put BOT_TOKEN
   TELEGRAM_WEBHOOK_SECRET="$(mise exec -- python -c 'import secrets; print(secrets.token_urlsafe(32))')"
   printf '%s' "$TELEGRAM_WEBHOOK_SECRET" | mise exec -- uv run pywrangler secret put TELEGRAM_WEBHOOK_SECRET
   ```

## Optional external review of unlisted reports

Set a random `REVIEW_SECRET` (generated like `TELEGRAM_WEBHOOK_SECRET`) to enable the `X-Review-Secret` endpoints ([API contract](behavior.md#external-review-of-unlisted-reports)).

```bash
mise exec -- uv run pywrangler secret put REVIEW_SECRET
```

Share the secret only with the external reviewer, then run the [interactive smoke test](operations.md#external-review-of-unlisted-reports) before enabling scheduled review.

## Optional model provider

Set any supported key in `MODEL_PROVIDERS` ([`src/anti_fwd_spam/constants.py`](../src/anti_fwd_spam/constants.py)) to enable semantic classification; that map defines endpoints, model IDs, and priority order.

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

Additional keys act only as fallbacks for transport and HTTP errors within the shared 4-attempt budget ([wire and retry contract](behavior.md#model-classification)).

Experiential's free route stops with HTTP 429 when its allowance runs out ([policy](https://platform.experientiallabs.ai/llms.txt)). Omit paid provider secrets if you do not want automatic paid failover. Stickers that reach classification submit still image bytes (up to `MAX_STICKER_FILE_BYTES` in [`src/anti_fwd_spam/telegram.py`](../src/anti_fwd_spam/telegram.py)); review image pricing and privacy terms before enabling a provider.

## Deploy and register the webhook

1. Deploy the Worker:

   ```bash
   mise exec -- uv run pywrangler deploy
   ```

2. Register `/webhook` on Telegram (one bot token supports one active webhook) and confirm `"ok":true` and `"result":true`:

   ```bash
   read -rp 'Worker HTTPS URL: ' WORKER_URL
   curl --silent --show-error --fail-with-body \
     "https://api.telegram.org/bot${BOT_TOKEN}/setWebhook" \
     --data-urlencode "url=${WORKER_URL%/}/webhook" \
     --data-urlencode "secret_token=${TELEGRAM_WEBHOOK_SECRET}" \
     --data-urlencode 'allowed_updates=["message","edited_message"]'
   unset TELEGRAM_WEBHOOK_SECRET BOT_TOKEN
   ```

## First verification

In a disposable test supergroup, verify a listed report, a registered source message, ordinary chat, a join-profile check, `/ban` on a join notice, `/allow` recovery, admin protection, and a lettered promotional sticker. Clean up test blacklist rows afterward via [Operations](operations.md#false-positives-and-restrictions).
