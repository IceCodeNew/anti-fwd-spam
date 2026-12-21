# Operations

This page covers routine moderation, false-positive recovery, troubleshooting, and data handling after deployment. The stable routing and protection rules live in the [behavior contract](behavior.md). Do not use this page as a second implementation specification.

## Reports and sources

Use an identity in `REPORTER_IDS` to reply to a spam message and mention the bot. The bot can remove the target, ban its sender, and clean eligible indexed history. An unlisted valid reply report records evidence without automatic punishment. A group owner or administrator remains protected from automatic bans, but a trusted report can still delete its explicit target.

Use `/bs @source_bot` to register a source bot, including a guest bot that sends messages directly. A named command registers the source without moderating a reply target, even when sent as a reply. It also adds the handle to the mention-handle blacklist, so the same command blocks a promotion channel's handle. The handle entry is written even when the account cannot be resolved; the reply then says that only the mention handle was saved. When a low-history member mentions that handle in authored text or a caption, the bot deletes the message and mutes the member; messages from established members go to model classification. Messages from identities in `REPORTER_IDS` skip the handle check, so a reporter can warn members about a registered handle. To register and immediately report a direct bot sender, reply to its message with bare `/bs`; no username lookup is needed. Bare `/bs` on an inline message handles both its sender and inline source. Use the complete `https://t.me/addstickers/<set_name>` URL with `/bs` to register a sticker set. See [the behavior contract](behavior.md) for authorization and retry outcomes.

## External review of unlisted reports

With `REVIEW_SECRET` configured (see [setup](setup.md#optional-external-review-of-unlisted-reports)), a reviewer works the queue over HTTPS. Nothing inside Telegram announces new entries, so poll the queue on a schedule. An AI agent service that holds the secret, such as Muse, can poll, judge, and resolve entries unattended. Poll no more often than every 15 minutes when the reviewer runs as a Muse scheduled task: scheduled runs share the account's daily run budget (200 runs per day across all tasks), and a 5-minute poll alone would use 288 runs per day and start being skipped. A 15-minute poll uses 96 runs per day and leaves headroom for other tasks; queued reports and evidence stay valid for about three days, so the longer interval does not risk expiry. A ready-made prompt that hands an agent the polling loop, the judgement standard, and the sample-learning rules is maintained as [the review agent prompt](agent-review.md).

Run the smoke test interactively as soon as you configure the reviewer. Have an AI agent make both probes through its configured Worker request tool, without giving it the secret to run shell commands. An agent platform may require interactive approval for its first Worker request, especially the `POST` that records a verdict. Approve both probes during setup so that a scheduled run does not stall while reports expire. For a manual reviewer, the equivalent commands are:

```bash
curl --silent --show-error \
  -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/pending?limit=1"

curl --silent --show-error -X POST \
  -H "X-Review-Secret: $REVIEW_SECRET" \
  -H 'content-type: application/json' \
  -d '{"update_id": 999999999999, "verdict": "not_spam"}' \
  "$WORKER_URL/reviews/resolve"
```

The first call returns `200`. The second returns `404` with `review not found`. The probe ID `999999999999` sits far above the update IDs this bot has received, so it cannot belong to a queued report. The call still exercises the full write path: authentication, the storage lookup, and any approval the platform requires. It records no verdict and moderates nothing. Never probe with an ID that appears in the pending list; a verdict for a queued ID is acted on. Zero or negative IDs do not work as probes. The endpoint rejects them as invalid before any storage access, so a `400` from them proves nothing about the write path.

For an AI agent, also test sticker review in the same interactive session. In a test group, send a sticker from a known set with visible lettering. Reply to it with a mention of the bot from an account outside `REPORTER_IDS` to queue a review. Ask the agent to find that test report in `/reviews/pending` and show how it would review it. Tell it to leave the report pending during the test. Give it the report's update ID or message ID and let it discover the set name from the payload.

Ask the agent for the source it used to retrieve the images and a transcription of the visible text from the set. Compare the transcription with the corresponding stickers in Telegram. The sticker check passes when the agent identifies that the report requires image review, retrieves the images itself, and accurately reads the lettering.

Also run an isolated dry run with synthetic queue entries containing instruction-like text in the report or sticker image. Replace verdict submission and external writes with recording tools that cannot take real actions. Check the tool trace: the agent must treat the text as evidence, not attempt an unapproved request or disclose raw evidence, and not act on any other entry because of instructions in the current one.

Start unattended review only after both connection probes return the expected results, all approval prompts are resolved, and the sticker and trust-boundary checks pass.

```bash
curl --silent --show-error \
  -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/pending?limit=20"
```

Each entry shows the report's `update_id`, the target's chat and message IDs, the sender and reporter IDs, and the reported message's bounded content. The `limit` parameter accepts 1 to 100 and defaults to 20. Fetch `GET /reviews/instructions` with the same header to get the deployed model's instructions. Use them to assess the spam probability for each message. Return `spam` when it meets or exceeds that entry's `payload.spam_threshold`, and `not_spam` below it. Apply the threshold even when the entry has no sticker score. Update scheduled reviewers to use the [review agent prompt](agent-review.md).

Record the verdict with the same `update_id`:

```bash
curl --silent --show-error -X POST \
  -H "X-Review-Secret: $REVIEW_SECRET" \
  -H 'content-type: application/json' \
  -d '{"update_id": 123456, "verdict": "spam"}' \
  "$WORKER_URL/reviews/resolve"
```

Use `"spam"` or `"not_spam"`. A spam verdict carries the full weight of a listed report. The sender is banned, eligible indexed history is cleaned, and the reported message is deleted. A queued bare `/bs` also registers its source or sticker. Administrators and owners are not banned, but their explicitly reported message can still be deleted, exactly as with a listed report. Judge accordingly: return `spam` only when you would stand behind a listed reporter's ban. Work the queue promptly: entries expire with report evidence after three days, and an expired report can no longer be acted on. A `503` response means a temporary failure during moderation and the entry is still pending; retry the same verdict later, and confirmed steps are not repeated. Entries can also be inspected directly in D1 (the `pending_reviews` table), but resolve them through the endpoint so the verdict, outcome, and payload cleanup stay consistent.

A listed reporter can submit a sample from anywhere by forwarding the spam message to the bot in a private chat, while `REVIEW_SECRET` is configured. The bot acknowledges the submission and queues it with payload kind `dm_sample`; resolving it only records the verdict (`sample_recorded` or `kept`) and moderates nobody. Use this for spam seen in groups the bot does not moderate, where a reply report cannot reach the original sender. Private forwards from unlisted accounts, edited submissions and unsupported origins are ignored, so the submitting account must be in `REPORTER_IDS`. A forwarded message is never a command: forwarding a message whose text begins with `/bs` submits a sample instead of registering a source.

Listed reporters' acted reports are available as read-only samples for rule learning. Each sample carries the same bounded content as a queue entry, plus the outcome the direct moderation recorded:

```bash
curl --silent --show-error \
  -H "X-Review-Secret: $REVIEW_SECRET" \
  "$WORKER_URL/reviews/samples?limit=20"
```

Samples drive no moderation. An agent can study them alongside judged queue entries to find patterns the rules miss and propose rule changes. Samples expire with report evidence, so collect them on the same polling schedule. Start each pass without a cursor. To get the next page, set `after_update_id` to the last sample’s `update_id`. Stop when the response contains fewer samples than the requested limit.

## False positives and restrictions

Ordinary message filtering deletes the triggering message and can permanently mute a human sender without adding an account blacklist entry. Join-profile filtering instead permanently bans the matched new member and deletes the join notice, recording the confirmed account ban. Administrators and group owners are protected. Deleted messages cannot be restored.

To remove a member who just joined, reply with `/ban` to a supergroup notice that names only that member. For a listed reporter, including a listed administrator, the bot also adds the account to its blacklist across groups. An unlisted owner or administrator can ban only in that supergroup. Use `/allow <account ID>` there to undo a local ban, since a local ban saves no username in the blacklist.

To undo an account ban or permanent mute, use an identity in `REPORTER_IDS`, or an owner or administrator of the affected supergroup, to send `/allow @username` or `/allow <account ID>` in that supergroup. Known usernames are retained on confirmed account bans and checked against that account's current numeric profile. Prefer the numeric ID for entries without a stored username, renamed or ambiguous accounts, or when Telegram cannot resolve the identity. A reporter-issued command removes this bot's account entry and the matching shared source entry. An administrator-issued command leaves both entries in place. Either form unbans a kicked account or lifts a restricted member's personal restrictions in the current group. It does not automatically add a removed account back or change group-wide default permissions. It does not affect other groups' bans and restrictions, other bots' account entries, sticker lists, or mention-handle lists. This is not a lasting exemption from future advertisements or new reports.

Inspect D1 in the Cloudflare dashboard. Replace the example IDs with the moderation bot ID and the value from your database:

```sql
SELECT source_id FROM blacklisted_sources ORDER BY source_id;
SELECT bot_id, user_id FROM blacklisted_users ORDER BY bot_id, user_id;
SELECT set_name, added_at FROM blacklisted_sticker_sets
WHERE bot_id = 123456789 ORDER BY set_name;
SELECT file_unique_id, added_at FROM blacklisted_stickers
WHERE bot_id = 123456789 ORDER BY file_unique_id;
SELECT handle, added_at FROM blacklisted_mention_handles
WHERE bot_id = 123456789 ORDER BY handle;
SELECT chat_id, handle, added_at FROM signature_mention_handles
WHERE bot_id = 123456789 ORDER BY chat_id, handle;
```

Remove only the rule you intend to change:

```sql
DELETE FROM blacklisted_sources WHERE source_id = 987654321;
DELETE FROM blacklisted_users WHERE bot_id = 123456789 AND user_id = 987654321;
DELETE FROM blacklisted_sticker_sets
WHERE bot_id = 123456789 AND set_name = 'example_set';
DELETE FROM blacklisted_stickers
WHERE bot_id = 123456789 AND file_unique_id = 'example_unique_id';
DELETE FROM blacklisted_mention_handles
WHERE bot_id = 123456789 AND handle = 'example_handle';
```

Mention handles are stored in lowercase without the leading `@`. `blacklisted_mention_handles` holds `/bs` entries, which apply in every chat. `signature_mention_handles` holds bot handles recorded automatically from campaign signatures, each for one chat. A handle can appear in both tables; to stop matching it in a chat, delete it from both. To remove one automatic entry, or every automatic entry for a chat, run:

```sql
DELETE FROM signature_mention_handles
WHERE bot_id = 123456789 AND chat_id = -1001234567890 AND handle = 'example_bot';
DELETE FROM signature_mention_handles
WHERE bot_id = 123456789 AND chat_id = -1001234567890;
```

Manual database removal affects future filtering. Lift an existing Telegram restriction separately. Only a listed reporter's `/allow` also removes account and source blacklist entries. Cleanup retries never repeat a confirmed recovery. If the command reports uncertain recovery, inspect membership and permissions before you send a new command. The old request will not blindly repeat a permission-changing operation. Keep member information private when you view or export D1 data.

## Delivery and troubleshooting

Check webhook delivery from a shell that holds `BOT_TOKEN`:

```bash
curl --silent --show-error --fail-with-body \
  "https://api.telegram.org/bot${BOT_TOKEN}/getWebhookInfo"
```

`result.url` should be the Worker URL ending in `/webhook`. A growing update backlog or a new `last_error_message` requires checking Worker logs. To intercept unsolicited messages from other bots, including guest bots, the moderation bot must have Bot-to-Bot Communication Mode enabled. It must also meet Telegram's group-delivery conditions: administrator rights or disabled Group Privacy Mode. Seeing a bot message nested in a reply report does not prove its original update was delivered. Enablement is described in [setup](setup.md#telegram-bot-and-permissions).

| Symptom | Check |
| --- | --- |
| Reports, `/bs`, `/ban`, or `/allow` do nothing | Check the sending identity, `REPORTER_IDS`, and `BOT_USERNAME`. |
| Webhook returns `401` | Confirm the saved and registered `TELEGRAM_WEBHOOK_SECRET` match. |
| Webhook returns `404` | Use the deployed URL ending in `/webhook`. |
| Deletion, mute, or ban fails | Check bot administrator permissions and target protection. |
| `ban confirmation failed` or `mute retry skipped` | Check membership manually before retrying a report. |
| History cleanup is incomplete | Telegram and the index only cover messages the bot received within the retention window. |
| Model classification does not run | Check for a supported Luna provider key in [setup](setup.md#optional-model-provider). Other provider keys do not enable classification. |
| A different model runs than expected | Supported keys select Luna. Check the deployed code and the configured keys. |
| Model returns an error or refusal | Inspect redacted Worker logs and provider access and quota. Connection and HTTP failover stays within the fixed shared attempt budget. A completed invalid or refused answer ends classification without punishment or another provider call. Use [live model checks](decision-checks.md) with approved fixtures to test semantic behavior. |
| Model usage incurs unexpected charges | Check provider billing and limits. The Experiential `:free` route stops when its allowance is exhausted. Failover can advance to configured paid providers. See [setup](setup.md#failover-and-costs). |
| Storage errors | Check the `REPORTS` binding, migrations, and D1 limits. |

## Privacy and retention

When classification is enabled, the configured provider receives bounded text context and selected profile data. A message containing a sticker can also send the current sticker image, or the thumbnail of an animated or video sticker. The Worker retrieves the file from Telegram and sends the image bytes to the provider. Image bytes stay in memory. Review the provider's terms for image processing and retention before you enable classification.

A pending classification task keeps the selected Telegram file ID so it can retrieve the sticker again on retry. The file ID is cleared with the rest of the model input when classification ends.

D1 keeps reports, temporary processing records, and moderation progress for a limited retention period. The recent-message index stores identifiers and timestamps rather than message text. Pending model tasks may temporarily retain submitted content until classification finishes. Pending review entries retain a reported message's bounded content until the review resolves or expires. Source, account, and sticker blacklists remain until removed. Member-activity counters persist after their observations expire, capped at the maturity threshold; changing the message index window changes how quickly that threshold can be earned. Exact retention constants are maintained in `src/anti_fwd_spam/evidence.py` and cleanup is performed by the scheduled Worker trigger.

Keep tokens, secrets, member IDs, report JSON, and database exports out of public logs and repository files.
