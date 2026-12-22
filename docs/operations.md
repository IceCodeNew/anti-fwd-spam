# Operations

Routine moderation, false-positive recovery, troubleshooting, and data handling. Routing and protection rules live in [the behavior contract](behavior.md).

## Reports and sources

- **Reply report:** reply to spam and mention the bot from an identity in `REPORTER_IDS` (bans sender, cleans eligible history, deletes target). Unlisted reports queue for external review.
- **Register source + mention handle:** `/bs @source_bot` (no reply moderation; writes the lowercase handle to the global mention-handle blacklist even if Telegram cannot resolve the account).
- **Register & report bot source:** bare `/bs` reply to a direct or inline bot message.
- **Register sticker set:** `/bs https://t.me/addstickers/<set_name>`.

See [behavior contract](behavior.md#scope-and-authorization) for authorization, protections, and retry rules.

## External review of unlisted reports

With `REVIEW_SECRET` set ([setup](setup.md#optional-external-review-of-unlisted-reports)), poll the queue over HTTPS (no Telegram notification is sent). On Muse scheduled tasks (200 runs/day shared budget), poll no more often than every 15 minutes (96 runs/day; entries stay valid ~3 days). Use [the review agent prompt](agent-review.md) for unattended AI review.

### Interactive smoke test

Run interactively before enabling unattended review (for AI agents, run through the configured Worker request tool so first-time approvals succeed):

```bash
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/pending?limit=1"

curl --silent --show-error -X POST -H "X-Review-Secret: $REVIEW_SECRET" \
  -H 'content-type: application/json' \
  -d '{"update_id": 999999999999, "verdict": "not_spam"}' \
  "$WORKER_URL/reviews/resolve"
```

Expected: `200`, then `404` (`review not found`). Never probe with a real queued ID; `<= 0` fails validation (`400`) before storage access.

For AI agents, also verify:
1. **Sticker review:** queue a test report on a lettered sticker, ask the agent to inspect `/reviews/pending` (leaving it pending), fetch the sticker set images itself, and transcribe the lettering accurately.
2. **Prompt-injection dry run:** feed synthetic instruction-like text/sticker entries with non-acting recording tools; verify the agent treats content as untrusted evidence, makes no unapproved requests, leaks no raw evidence, and never acts on other entries.

### Manual review commands

```bash
# Pending queue (limit 1–100, default 20)
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/pending?limit=20"

# Deployed model instructions
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/instructions"

# Record verdict ("spam" or "not_spam"); 503 means retry later
curl --silent --show-error -X POST -H "X-Review-Secret: $REVIEW_SECRET" \
  -H 'content-type: application/json' \
  -d '{"update_id": 123456, "verdict": "spam"}' \
  "$WORKER_URL/reviews/resolve"

# Acted listed-report samples (paginate with &after_update_id=<last_id>)
curl --silent --show-error -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/samples?limit=20"
```

Always resolve via `POST /reviews/resolve` rather than editing `pending_reviews` directly so verdict, outcome, and payload cleanup stay consistent. Listed reporters can also forward spam to the bot in DM to queue a non-moderating `dm_sample` ([details](behavior.md#external-review-of-unlisted-reports)).

## False positives and restrictions

- **Ban a joiner:** reply `/ban` to a single-member supergroup join notice (`REPORTER_IDS` adds cross-group blacklist; unlisted owner/admin bans locally only—undo with `/allow <account ID>`).
- **Undo ban/mute:** send `/allow @username` or `/allow <account ID>` in the affected supergroup. Listed reporters also remove account and shared source blacklist entries; unlisted owners/admins restore local access only. Use the numeric ID when a username is missing, renamed, or ambiguous.

Inspect or manually remove D1 blacklist rows (replace example IDs):

```sql
SELECT source_id FROM blacklisted_sources ORDER BY source_id;
SELECT bot_id, user_id FROM blacklisted_users ORDER BY bot_id, user_id;
SELECT set_name, added_at FROM blacklisted_sticker_sets WHERE bot_id = 123456789 ORDER BY set_name;
SELECT file_unique_id, added_at FROM blacklisted_stickers WHERE bot_id = 123456789 ORDER BY file_unique_id;
SELECT handle, added_at FROM blacklisted_mention_handles WHERE bot_id = 123456789 ORDER BY handle;
SELECT chat_id, handle, added_at FROM signature_mention_handles WHERE bot_id = 123456789 ORDER BY chat_id, handle;
```

```sql
DELETE FROM blacklisted_sources WHERE source_id = 987654321;
DELETE FROM blacklisted_users WHERE bot_id = 123456789 AND user_id = 987654321;
DELETE FROM blacklisted_sticker_sets WHERE bot_id = 123456789 AND set_name = 'example_set';
DELETE FROM blacklisted_stickers WHERE bot_id = 123456789 AND file_unique_id = 'example_unique_id';
DELETE FROM blacklisted_mention_handles WHERE bot_id = 123456789 AND handle = 'example_handle';
DELETE FROM signature_mention_handles WHERE bot_id = 123456789 AND chat_id = -1001234567890 AND handle = 'example_bot';
```

Handles are lowercase without `@`. `blacklisted_mention_handles` is global (`/bs`); `signature_mention_handles` is per-chat (campaign signatures). Manual D1 deletion affects future filtering only; lift existing Telegram restrictions separately. On uncertain `/allow` recovery, inspect Telegram permissions before retrying.

## Delivery and troubleshooting

```bash
curl --silent --show-error --fail-with-body \
  "https://api.telegram.org/bot${BOT_TOKEN}/getWebhookInfo"
```

Verify `result.url` ends in `/webhook` and check `last_error_message`. To intercept other bots (including guest bots), enable Bot-to-Bot Communication Mode plus admin rights or disabled Group Privacy Mode ([setup](setup.md#telegram-bot-and-permissions)).

| Symptom | Check |
| --- | --- |
| Commands/reports do nothing | Verify sender ID, `REPORTER_IDS`, and `BOT_USERNAME`. |
| Webhook `401` / `404` | Match `TELEGRAM_WEBHOOK_SECRET`; verify URL ends in `/webhook`. |
| Delete/mute/ban fails | Check bot admin permissions and target admin protection. |
| `ban confirmation failed` / `mute retry skipped` | Inspect Telegram membership/permissions before retrying. |
| Incomplete history cleanup | Index covers only messages received within the retention window. |
| Model does not run / wrong model | Check supported Luna keys in [setup](setup.md#optional-model-provider). |
| Model error/refusal or unexpected cost | Check Worker logs, quota, and paid failover keys ([setup](setup.md#failover-and-costs)); test via [live model checks](decision-checks.md). |
| Storage errors | Check `REPORTS` D1 binding, migrations, and D1 limits. |

## Privacy and retention

Model providers receive bounded text, selected profiles, and (for stickers) in-memory still image bytes (never persisted in D1; only `file_id` is kept while a task is pending). D1 retention constants live in `src/anti_fwd_spam/evidence.py`, cleaned by the scheduled trigger. Keep secrets, member IDs, report JSON, and D1 exports private.
