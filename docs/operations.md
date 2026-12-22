# Operations

This runbook covers routine moderation commands, external review procedures, D1 blacklist inspection, troubleshooting, and data handling. Authoritative routing and protection rules live in [the behavior contract](behavior.md).

## Reports and sources

- **Report spam:** Reply to the message and mention the bot from an identity in `REPORTER_IDS`.
- **Register a source and mention handle:** Send `/bs @source_bot`. The bot records the lowercase handle globally even when Telegram cannot resolve the account.
- **Register and report a bot source:** Reply to a direct or inline bot message with bare `/bs`.
- **Register a sticker set:** Send `/bs https://t.me/addstickers/<set_name>`.

See [Scope and authorization](behavior.md#scope-and-authorization) for permissions, self-exclusion, and retry rules.

## External review of unlisted reports

With `REVIEW_SECRET` configured ([setup](setup.md#optional-external-review-of-unlisted-reports)), poll the queue over HTTPS because the bot sends no Telegram notifications for unlisted reports. On Muse scheduled tasks (200 runs per day shared budget), poll no more often than every 15 minutes (96 runs per day); queued entries remain valid for 3 days (`RETENTION_SECONDS` in `src/anti_fwd_spam/evidence.py`). For unattended AI review, use [the review agent prompt](agent-review.md).

### Interactive smoke test

Run these checks interactively before enabling unattended review. If you use an AI agent, execute the HTTP probes through its configured Worker request tool so first-time write approvals complete interactively.

Do not probe with an `update_id` from `/reviews/pending`, because resolving a queued ID executes moderation. Do not use `0` or negative IDs, because they fail input validation (`400`) before touching storage.

1. Probe the read and write endpoints:

   ```bash
   curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
     "$WORKER_URL/reviews/pending?limit=1"

   curl --silent --show-error -X POST -H "X-Review-Secret: $REVIEW_SECRET" \
     -H 'content-type: application/json' \
     -d '{"update_id": 999999999999, "verdict": "not_spam"}' \
     "$WORKER_URL/reviews/resolve"
   ```

   Expect HTTP `200` from the first call and HTTP `404` (`review not found`) from the second.
2. **AI sticker check:** Queue an unlisted test report on a lettered sticker, ask the agent to inspect `/reviews/pending` without resolving it, retrieve the set images itself, and transcribe the lettering accurately.
3. **AI trust-boundary dry run:** Feed synthetic entries containing prompt-injection text or image lettering to non-acting recording tools. Confirm that the agent treats all content as untrusted evidence, makes no unapproved requests, leaks no raw evidence, and never acts on other entries.

### Manual review commands

Always record verdicts through `POST /reviews/resolve` rather than editing `pending_reviews` in D1 so verdict, outcome, and payload cleanup stay consistent.

```bash
# List pending reports (limit 1 to 100, default 20)
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/pending?limit=20"

# Fetch the deployed decision instructions
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/instructions"

# Submit a verdict ("spam" or "not_spam"); HTTP 503 means retry later
curl --silent --show-error -X POST -H "X-Review-Secret: $REVIEW_SECRET" \
  -H 'content-type: application/json' \
  -d '{"update_id": 123456, "verdict": "spam"}' \
  "$WORKER_URL/reviews/resolve"

# Fetch acted listed-report samples (paginate with &after_update_id=<last_id>)
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/samples?limit=20"
```

Listed reporters can also forward spam to the bot in a private chat to queue a non-moderating `dm_sample` ([details](behavior.md#external-review-of-unlisted-reports)).

## False positives and restrictions

- **Ban a joiner:** Reply `/ban` to a single-member supergroup join notice. Use `/allow <account ID>` to undo a local administrator ban, because local bans store no username in D1.
- **Undo a ban or mute:** Send `/allow @username` or `/allow <account ID>` in the affected supergroup. Prefer the numeric ID when a username is missing, renamed, or ambiguous. If `/allow` reports uncertain recovery, inspect Telegram membership and permissions before retrying.

Inspect D1 blacklists in the Cloudflare dashboard (replace the example IDs with your bot and chat IDs):

```sql
SELECT source_id FROM blacklisted_sources ORDER BY source_id;
SELECT bot_id, user_id FROM blacklisted_users ORDER BY bot_id, user_id;
SELECT set_name, added_at FROM blacklisted_sticker_sets WHERE bot_id = 123456789 ORDER BY set_name;
SELECT file_unique_id, added_at FROM blacklisted_stickers WHERE bot_id = 123456789 ORDER BY file_unique_id;
SELECT handle, added_at FROM blacklisted_mention_handles WHERE bot_id = 123456789 ORDER BY handle;
SELECT chat_id, handle, added_at FROM signature_mention_handles WHERE bot_id = 123456789 ORDER BY chat_id, handle;
```

Delete only the entry you intend to remove. Handles are stored in lowercase without `@`; `blacklisted_mention_handles` applies globally (`/bs`), while `signature_mention_handles` applies per chat (campaign signatures). Manual D1 deletion affects future filtering only and does not lift existing Telegram restrictions.

```sql
DELETE FROM blacklisted_sources WHERE source_id = 987654321;
DELETE FROM blacklisted_users WHERE bot_id = 123456789 AND user_id = 987654321;
DELETE FROM blacklisted_sticker_sets WHERE bot_id = 123456789 AND set_name = 'example_set';
DELETE FROM blacklisted_stickers WHERE bot_id = 123456789 AND file_unique_id = 'example_unique_id';
DELETE FROM blacklisted_mention_handles WHERE bot_id = 123456789 AND handle = 'example_handle';
DELETE FROM signature_mention_handles WHERE bot_id = 123456789 AND chat_id = -1001234567890 AND handle = 'example_bot';
```

## Delivery and troubleshooting

Inspect Telegram's webhook status from a shell with `BOT_TOKEN` set:

```bash
curl --silent --show-error --fail-with-body \
  "https://api.telegram.org/bot${BOT_TOKEN}/getWebhookInfo"
```

Confirm that `result.url` ends in `/webhook` and check `last_error_message`. To moderate messages from other bots (including guest bots), enable Bot-to-Bot Communication Mode plus administrator rights or disabled Group Privacy Mode ([setup](setup.md#telegram-bot-and-permissions)).

| Symptom | Check |
| --- | --- |
| Commands or reports do nothing | Verify the sender ID, `REPORTER_IDS`, and `BOT_USERNAME`. |
| Webhook returns `401` or `404` | Match `TELEGRAM_WEBHOOK_SECRET` and confirm the URL ends in `/webhook`. |
| Delete, mute, or ban fails | Check bot administrator permissions and target administrator protection. |
| `ban confirmation failed` or `mute retry skipped` | Inspect Telegram membership and permissions manually before retrying. |
| History cleanup is incomplete | The index covers only messages received within `MESSAGE_WINDOW_SECONDS`. |
| Model does not run or runs a different route | Verify configured Luna keys against `MODEL_PROVIDERS` ([setup](setup.md#optional-model-provider)). |
| Model errors, refusals, or unexpected charges | Check Worker logs, provider quota, and paid failover keys ([setup](setup.md#failover-and-costs)); run [live model checks](decision-checks.md). |
| Storage errors | Check the `REPORTS` D1 binding, applied migrations, and D1 limits. |

## Privacy and retention

When classification is enabled, the bot sends bounded text, selected profiles, and (for stickers) in-memory still image bytes to the configured provider. Image bytes are never stored in D1; only the sticker `file_id` is retained until the task finishes. Retention constants are defined in `src/anti_fwd_spam/evidence.py` (`RETENTION_SECONDS` and `MESSAGE_WINDOW_SECONDS`) and enforced by the scheduled trigger. Keep secrets, member IDs, report JSON, and D1 exports out of logs and repositories.
