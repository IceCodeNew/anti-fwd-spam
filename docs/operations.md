# Operations

This runbook covers external review, false-positive recovery, D1 blacklist maintenance, and troubleshooting. Everyday command usage lives in [README.md](../README.md#usage); authoritative rules live in [the behavior contract](behavior.md).

## External review of unlisted reports

With `REVIEW_SECRET` configured ([setup](setup.md#optional-external-review-of-unlisted-reports)), poll the queue over HTTPS because the bot sends no Telegram notifications for unlisted reports. On Muse scheduled tasks (200 runs/day shared budget), poll no more often than every 15 minutes (96 runs/day); entries stay valid for `RETENTION_SECONDS` ([`src/anti_fwd_spam/evidence.py`](../src/anti_fwd_spam/evidence.py)). For unattended AI review, use [the review agent prompt](agent-review.md).

### Interactive smoke test

Run these checks interactively before scheduling unattended review. When using an AI agent, execute HTTP probes through its configured Worker request tool so write approvals complete interactively.

Do not probe with a live `update_id` from `/reviews/pending` (resolving it runs moderation) or with `0`/negative IDs (they fail `400` validation before touching storage).

1. Probe read and write endpoints and confirm HTTP `200` on the first call and HTTP `404` (`review not found`) on the second:

   ```bash
   curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
     "$WORKER_URL/reviews/pending?limit=1"

   curl --silent --show-error -X POST -H "X-Review-Secret: $REVIEW_SECRET" \
     -H 'content-type: application/json' \
     -d '{"update_id": 999999999999, "verdict": "not_spam"}' \
     "$WORKER_URL/reviews/resolve"
   ```

2. **AI sticker check:** Use a retained, known benign lettered sticker from `/reviews/samples` or a pending test entry. Run the [read-only check](#read-a-sticker-set), verify the transcription and leave the entry untouched.
3. **AI trust-boundary dry run:** Feed synthetic prompt-injection text and image lettering to non-acting tools and verify the agent treats all content as untrusted data, makes no unapproved requests, leaks no raw evidence, and never touches other entries.

### Read a sticker set

Use the same authenticated Worker client with redirects disabled and `X-Review-Secret` scoped to the configured Worker. No Telegram credentials are needed by the client. See the [HTTP contract](behavior.md#external-review-of-unlisted-reports) for bounds and status codes.

1. Copy only the top-level `update_id` from pending or samples. GET `/reviews/stickers?update_id=U`. Keep the title, total and version in the private review environment. A nonempty `missing` means the set is incomplete.
2. For each index from 0 to total minus one, sequentially GET `/reviews/stickers?update_id=U&index=I&version=V`. Check the returned version and index, decode the image data URL locally, and inspect the lettering. Never fetch embedded links or print image data or credentials.
3. Recheck the manifest version after the last image. On 409 or a changed version, discard the batch and restart on the next pass. Require every index to decode and be legible. Leave incomplete pending reports unresolved and retry transient failures next pass. Never resolve listed samples. This smoke check uses GET only and requires no new report.

### Manual review commands

Record verdicts only through `POST /reviews/resolve` (never edit `pending_reviews` directly in D1) so verdict, outcome, and payload cleanup stay consistent.

```bash
# List pending reports (limit 1-100, default 20)
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/pending?limit=20"

# Fetch deployed decision instructions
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

## False positives and restrictions

- **Undo a ban or mute:** Run `/allow @username` or `/allow <account ID>` in the affected supergroup. Use the numeric ID when a username is missing, renamed, ambiguous, or from a local admin `/ban` (which stores no username in D1). If `/allow` reports uncertain recovery, inspect Telegram membership and permissions before retrying.

Inspect D1 blacklists in the Cloudflare dashboard (replace the example bot and chat IDs):

```sql
SELECT source_id FROM blacklisted_sources ORDER BY source_id;
SELECT bot_id, user_id FROM blacklisted_users ORDER BY bot_id, user_id;
SELECT set_name, added_at FROM blacklisted_sticker_sets WHERE bot_id = 123456789 ORDER BY set_name;
SELECT file_unique_id, added_at FROM blacklisted_stickers WHERE bot_id = 123456789 ORDER BY file_unique_id;
SELECT handle, added_at FROM blacklisted_mention_handles WHERE bot_id = 123456789 ORDER BY handle;
SELECT chat_id, handle, added_at FROM signature_mention_handles WHERE bot_id = 123456789 ORDER BY chat_id, handle;
```

Delete only the targeted entry. Handles are stored lowercase without `@`; `blacklisted_mention_handles` applies globally (`/bs`), while `signature_mention_handles` applies per chat. Manual D1 deletion affects future filtering only and does not lift existing Telegram restrictions.

```sql
DELETE FROM blacklisted_sources WHERE source_id = 987654321;
DELETE FROM blacklisted_users WHERE bot_id = 123456789 AND user_id = 987654321;
DELETE FROM blacklisted_sticker_sets WHERE bot_id = 123456789 AND set_name = 'example_set';
DELETE FROM blacklisted_stickers WHERE bot_id = 123456789 AND file_unique_id = 'example_unique_id';
DELETE FROM blacklisted_mention_handles WHERE bot_id = 123456789 AND handle = 'example_handle';
DELETE FROM signature_mention_handles WHERE bot_id = 123456789 AND chat_id = -1001234567890 AND handle = 'example_bot';
```

## Delivery and troubleshooting

Check Telegram webhook health (confirm `result.url` ends in `/webhook` and inspect `last_error_message`):

```bash
curl --silent --show-error --fail-with-body \
  "https://api.telegram.org/bot${BOT_TOKEN}/getWebhookInfo"
```

| Symptom | Check |
| --- | --- |
| Commands or reports do nothing | Verify sender ID, `REPORTER_IDS`, and `BOT_USERNAME`. |
| Bot messages are ignored | Enable Bot-to-Bot Communication Mode plus admin rights or disabled Group Privacy Mode ([setup](setup.md#telegram-bot-and-permissions)). |
| Webhook returns `401` or `404` | Match `TELEGRAM_WEBHOOK_SECRET` and confirm the URL ends in `/webhook`. |
| Delete, mute, or ban fails | Verify bot admin permissions and target admin protection. |
| `ban confirmation failed` or `mute retry skipped` | Inspect Telegram membership and permissions manually before retrying. |
| History cleanup is incomplete | The index covers only messages within `MESSAGE_WINDOW_SECONDS` ([`src/anti_fwd_spam/evidence.py`](../src/anti_fwd_spam/evidence.py)). |
| Model does not run or routes unexpectedly | Check configured keys against `MODEL_PROVIDERS` ([setup](setup.md#optional-model-provider)). |
| Model errors, refusals, or unexpected charges | Check Worker logs, provider quota, and paid failover keys ([setup](setup.md#failover-and-costs)); run [live model checks](decision-checks.md). A provider failure logs a `Model request failed` warning with the provider host, HTTP status, and error code; an unusable answer logs `Model response rejected`. |
| Storage errors | Check the `REPORTS` D1 binding, applied migrations, and D1 limits. |

## Latency and database location

Moderation awaits each D1 and Telegram call before the next one, so round trips dominate webhook latency. Telegram webhooks arrive in Amsterdam, `fetch()` runs there, and the D1 primary is in `WEUR`. Leave `placement` unset: in production, Telegram calls took up to four times as long from Seattle as from Amsterdam.

To find a location problem, open the Worker's **Observability** traces and check the spans under `POST /webhook`:

1. `cloudflare.colo` is the location that ran the Worker. Expect one in western Europe.
2. `cloudflare.d1.response.served_by_colo` is the location of the D1 primary. Expect one in western Europe.
3. Compare the duration of the D1 spans with `cloudflare.d1.response.sql_duration_ms`. A large difference is network time between the Worker and the D1 primary.

## Privacy and data handling

Retention bounds and stored tables are defined in [Stored state and privacy](behavior.md#stored-state-and-privacy). Keep secrets, member IDs, report JSON, and D1 exports out of logs and repositories.
