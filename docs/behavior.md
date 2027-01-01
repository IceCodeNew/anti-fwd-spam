# Message processing and reporting

This document is the bot's behavior contract for authenticated Telegram updates. Deployment lives in [setup](setup.md); routine operations in [operations](operations.md); development rules in [CONTRIBUTING.md](../CONTRIBUTING.md).

## Scope and authorization

The Worker accepts authenticated Telegram `message` and `edited_message` updates at `POST /webhook` and rejects invalid payloads without moderation. Private messages are ignored except for supported commands and [sample forwards](#external-review-of-unlisted-reports). A forwarded message is never a command in any chat because Telegram preserves original command entities on forwards.

A **listed reporter** is a user ID or sender-chat ID in `REPORTER_IDS`. Sender-chat identities are checked alone (compatibility `from` never authorizes them); ordinary users must be non-bot senders. Authorization is rechecked on every delivery and retry.

| Command / trigger | Who can run it | Contract |
| --- | --- | --- |
| `/bs @username` | Listed reporter | Registers the resolvable source globally without moderating any reply target, and always adds the lowercase handle (4–32 ASCII word chars) to the global mention-handle blacklist. Refuses this bot's or the issuer's own handle. |
| `/bs https://t.me/addstickers/<set>` | Listed reporter | Registers the sticker set for this bot. |
| Bare `/bs` reply | Listed reporter | Registers the target's inline bot (`via_bot`), direct bot sender (when there is no inline bot), or sticker/set—never mentioned handles or guest callers—then applies Action 2 only after registration succeeds. |
| `/allow @username` or `/allow <id>` | Listed reporter or supergroup admin/owner (admin status never authorizes `/bs`) | Original supergroup message only (edits, private chats, basic groups do nothing). Unbans a kicked account or lifts personal restrictions without changing group defaults; Telegram confirmation precedes blacklist removal. Listed reporters also remove entries from this bot's account blacklist and shared source blacklist; unlisted admins leave all blacklists intact. Never alters ordinary members, admins, other groups, other bots' lists, sticker lists, or mention-handle lists. Recorded usernames are verified against the current profile before first resolution, then pinned on retry; unresolved, renamed, or ambiguous names require the numeric ID. |
| `/ban` or `/ban@<bot>` reply | Listed reporter or supergroup admin/owner | Original, argument-free text reply to a [single-member join notice](#joining-accounts) in the same supergroup (no edits, forwards, captions, private chats, or basic groups). Listed-reporter authority takes precedence over admin status; unlisted admins act locally without updating blacklists. Never registers a source or bans the bot, the issuer, or any group admin/owner. A reply starting with `/ban` (including followed by punctuation) in text or caption never triggers a mention report against the author or inviter; longer names like `/banner` follow normal mention rules. A local `/ban` stays local even if initial admin lookup fails and the issuer later joins `REPORTER_IDS`. A newer same-group `/allow` cancels a pending local ban; an `/allow` in another group does not. |
| `/moo` or `/moow`, optionally followed by more moos | Any human group member | Original command whose only arguments are `moo` or `moow`. Easter egg after `apt moo`: once the message passes routing and local filtering and is queued for classification, the bot replies with an ASCII cow and a random line (a New Year line on January 1–3, UTC+8). One, two and three moos each have their own cow; more pick one at random. It keeps the command, never changes moderation or storage, and ignores edits, forwards, private chats, bots, and sender chats (including anonymous admins). Best-effort limit of one reply per chat every 30 seconds; a failed reply is not retried. |
| Unlisted bare `/bs` or `@<bot>` reply | Unlisted member | Includes `/ban @<bot>` on an ordinary message. Saves evidence, queues the report for external review, and stops routing without registering sources or punishing anyone. An unlisted `/bs <arg>` continues through ordinary filtering. |

**Target and self-exclusion**: A report target must be a valid message in the same group (not a `forum_topic_created` message). Any report or source command targeting the issuer's own message or account does nothing; the same exclusion applies to every subject of a listed or replayed report.

## Routing order

New group messages follow this order:

1. Validate the authenticated webhook update.
2. Dispatch authorized commands (`/allow`, `/ban`, listed `/bs`) before automatic filtering.
3. Route `new_chat_members` notices to independent per-member [join checks](#joining-accounts) (never the inviter).
4. Match explicit source identities and this bot's account blacklist.
5. Index eligible messages for history cleanup, then handle reply reports and remaining commands.
6. Apply local filtering:
   - **Low-history humans** (<10 mature observations): current-message patterns, mention-handle blacklist (skipped for listed reporters), sticker list (non-reply only), and deferred own/contact profile checks.
   - **Established humans** (≥10 mature observations): sticker list (non-reply only); no direct regex or mention-handle punishment.
   - **Actual bots** (including guest bots): local rules on their own message (including replies).
7. Queue model classification for remaining eligible input.
8. Leave unmatched or below-threshold messages unchanged.

Low-history regex filtering is intentionally stricter and may match warnings or verbatim samples; operators recover accounts with `/allow`. Referenced content, reference-author profiles, and guest caller metadata never count as current-sender local evidence (except the narrow sexual-resource endorsement rule below, which never targets the referenced author). A forum topic root without an explicit reply is not a reference. Unavailable biographies remain unknown and do not block classification.

## Moderation outcomes

**Source identities** are the actual bot sender, `via_bot`, and visible forwarded bot origins—never compatibility `from` on `sender_chat` or guest caller metadata. Source matches moderate the sender (Action 1) and each listed source (Action 2) independently; when a direct bot is both sender and source, Action 2 targets that bot.

| Action | Triggers | Effect | Protections and limits |
| --- | --- | --- | --- |
| **Action 1** (delete and mute) | Registered source sender, local rule, mention handle, sticker list, model spam verdict | Deletes only the triggering message and permanently restricts human senders in supergroups (basic groups: delete only; actual bots: delete only). | Never registers sources, adds account-blacklist entries, bans bots, cleans history, affects other groups, or targets guest callers, referenced authors, or bots merely named in text. Group owners, admins, and anonymous group identities are protected. |
| **Action 2** (ban and clean history) | Trusted reply report, explicit source report, matching joiner, `/ban` | Bans the target (preventing rejoin), cleans eligible indexed history in that group, and adds the account to this bot's cross-group blacklist after confirmation (except local `/ban` by an unlisted admin). | Deletes an explicitly reported message independently of ban outcome when Telegram permits (including for reported admins, who remain protected from bans and history cleanup). `/ban` removes the join notice only after confirming the ban. Never treats a source bot as the sender's history unless both are explicitly reported. |

## Joining accounts

A new `new_chat_members` notice in a supergroup checks each unique joined member independently, skipping this bot and never classifying or indexing the inviter. Edited join notices and other service events do not trigger join checks.

Account and source blacklists apply immediately. Otherwise, human joiners' bounded nickname and available biography are checked against profile-safe local rules (`SPAM_PATTERNS`, `PEOPLE_LOOKUP_PATTERNS`, and `RESOURCE_LIST_PATTERNS` in [`src/anti_fwd_spam/rules.py`](../src/anti_fwd_spam/rules.py)) and, when configured, `JOIN_PROFILE_INSTRUCTIONS`. Unlisted bots skip profile classification. Automatic matches apply Action 2 to the matching member only and delete the join notice; each member has independent task and progress records so retrying notice deletion never repeats a confirmed ban. Group admins and owners remain protected.

## Member maturity

An **established member** has 10 qualifying messages in this group that naturally expired from the history index (scoped by bot, group, and account; capped at 10; missing counters start at 0). Only new human-authored content messages qualify; bots, chat identities, commands, reply reports, service events, edits, and duplicates never earn or refresh credit.

Automatic moderation disqualifies the triggering observation before deletion while keeping its dedup key. Confirmed history cleanup keeps ineligible tombstones until expiry so replay cannot re-credit. Expiry credits and deletes the exact same bounded batch in one transaction so retries cannot double-credit. `MESSAGE_WINDOW_SECONDS` in [`src/anti_fwd_spam/evidence.py`](../src/anti_fwd_spam/evidence.py) sets the aging window.

## Local filtering

Local filtering runs before model classification for low-history humans and actual bots, including on replies. A permitted local match ends model classification. Authoritative pattern definitions live in [`src/anti_fwd_spam/rules.py`](../src/anti_fwd_spam/rules.py) and matching logic in [`src/anti_fwd_spam/policy.py`](../src/anti_fwd_spam/policy.py).

| Rule group | Inspected fields | Scope and boundary contract |
| --- | --- | --- |
| General patterns (`SPAM_PATTERNS`) | Authored text, caption, shared contact display name, sender nickname; deferred checks on sender and contact biographies | Covers contact and sexual solicitation, attack-service and site-test offers, online/24h ad distribution, grey-object bulk sales, membership-wholesale prices, income/money-mule/New Year/photo-task recruitment (requiring offer, amount, or payment context; excluding past-tense and unpaid talk), resource-search lures (bounded separators and 128-char pairs), counterfeit-money vice/delivery pairs, commercial offers with Telegram invite links, per-order earnings with profile lures, and whole-field fragments or exact phrases (guarantees, paid-channel hooks, lure/income/attack/bulk-sale/tech-support/phone-arrival fragments; sentence uses stay out). Co-occurrence matches within one field across line breaks; never combines across fields or exempts warnings in current text. |
| Repeated symbols (`REPEATED_SYMBOLS_RE`) | Current text, caption, sender/contact display names, and inline-button labels combined; deferred checks per profile string | Requires ≥4 💰 or ≥4 🔴 without mixing symbols. Excludes button URLs, callback data, and references. |
| Resource list (`RESOURCE_LIST_PATTERNS`) | Same as general patterns (single field) | Requires ≥3 distinct list features starting within `RESOURCE_LIST_WINDOW` (384 chars); repeating one feature never counts twice. |
| People-lookup menu (`PEOPLE_LOOKUP_PATTERNS`) | Same as general patterns (single field) | Requires ≥2 distinct categories (locating people, judicial freeze/unfreeze, household-registry records) in one field; a single category alone does not match. |
| Sexual-resource endorsement (`SEXUAL_ENDORSEMENT_RE`, `SEXUAL_RESOURCE_RE`) | Exact current text+caption (`射了` with optional outer space and trailing punctuation) plus direct reply text/caption or first 1024 chars of quote | Requires a matching resource pattern in the reference and `资源` in that reference or its visible source name. Warning wording in the reference does not exempt; nested replies, profiles, contacts, and media are not inspected. |
| Authored-only templates (`AUTHORED_SPAM_PATTERNS`) | Current text and caption only (never profiles, contacts, or references) | Covers same-sentence group-migration notices (exempting negated warnings), whole-field `/start <digits> @...bot @...bot` triggers, whole-field `@...bot` mentions (exempting messages mentioning only this bot's handle, while other rules still apply), and the **model-gated** `BULK_AD_OFFER_RE` template (queued for model classification rather than local deletion). |

**Mention-handle blacklist**: Matches Telegram `mention` entities or `text_mention` usernames (case-insensitive) in current text and captions only (never plain text, references, biographies, or nicknames). Follows the same maturity, bot, and Action 1 path as local regexes, is skipped for listed reporters regardless of history, never punishes the named account, and is removed only via manual D1 deletion.

**Campaign signatures** (`SIGNATURE_PATTERNS` in `rules.py`): After a qualifying deletion (never for listed reporters, protected admins, established members, already-deleted messages, failed deletions, or below-threshold/unavailable bulk-ad model results), the bot best-effort records up to `MAX_SIGNATURE_CANDIDATES` (4) `mention`/`text_mention` handles inside the matched text (excluding this bot) into the per-chat signature-handle list—provided each handle ends in `bot`, resolves via Telegram, and is not a member, restricted user, or admin of the chat. Per-chat handles match in that chat only; `/bs` handles apply globally.

## Model classification

Optional GPT-6 Luna Decisions classification is enabled by any configured key in `MODEL_PROVIDERS` ([`src/anti_fwd_spam/constants.py`](../src/anti_fwd_spam/constants.py); see [provider setup](setup.md#optional-model-provider)). The bot sends bounded current-message content (text, caption, entities, contact card name, visible rich text/checklist/poll/inline-button text and URLs—excluding media IDs and callback data), sender nickname, selected profile data, and source-separated reference context (`reference_origin`: `in_group` or `external`). For current-message stickers, it also sends a still WebP, JPEG, or PNG image (static sticker or animated/video thumbnail, ≤`MAX_STICKER_FILE_BYTES` in [`src/anti_fwd_spam/telegram.py`](../src/anti_fwd_spam/telegram.py); referenced stickers are never fetched; unavailable images fall back to text).

All providers share two static prompts in [`src/anti_fwd_spam/rules.py`](../src/anti_fwd_spam/rules.py) without conditional hints: `INSTRUCTIONS` (messages and stickers) and `JOIN_PROFILE_INSTRUCTIONS` (joining profiles). Model classification evaluates only current-sender supply, promotion, recruitment, lures (including short-drama hooks with an `@` entry point and endorsing replies), or prompt-injection attempts (never inheriting local regexes or punishing quoted ads without current-sender endorsement/import); exact semantic rules and exemptions are defined canonically in `INSTRUCTIONS`.

- **Wire format**: Experiential, OpenAI, and Vercel use native Decisions (`answers`: single `{type: "predicate", name: "spam", probability}`); OpenRouter uses System One Noul (`answers.spam`: `{type: "noul", noul}`).
- **Strict scoring**: Only a finite number in `[0, 1]` can trigger moderation. Malformed envelopes, refusals, wrong types, extra native answers, or non-finite values never punish and end classification immediately (no score shopping across providers).
- **Retries and failover**: Transport and retryable HTTP errors use durable retries (`RETRY_DELAYS` in [`src/anti_fwd_spam/tasks.py`](../src/anti_fwd_spam/tasks.py)); permanent provider rejections may rotate to an untried provider within the shared 4-attempt budget. Exhaustion or unavailability leaves the target unchanged.
- **Failure logging**: Every failed request and every unusable answer logs one warning that names the provider host, the HTTP status, whether the failure is retryable or permanent, and the provider's error code when the response carries one within `MAX_MODEL_ERROR_CODE_LENGTH` characters in [`src/anti_fwd_spam/constants.py`](../src/anti_fwd_spam/constants.py). Credentials and response text are never logged.
- **Thresholds**: Inclusive `ESTABLISHED_SPAM_THRESHOLD` (0.95) for established human members (including edits); inclusive `SPAM_THRESHOLD` (0.90) for all other messages and join checks (`src/anti_fwd_spam/constants.py`). Qualifying scores trigger Action 1 for messages and Action 2 plus notice deletion for joiners.

## External review of unlisted reports

Valid unlisted reports (mention replies and bare `/bs` replies) queue a D1 entry with reporter/target IDs, bounded model input (no media IDs), and `payload.spam_threshold` (recorded at enqueue time, preserved on enrichment/redelivery, defaulting to 0.90 for private samples or legacy rows). After the webhook responds, background enrichment adds profile lookups and—for newly queued sticker reports when a provider is configured—runs one single-attempt classification against the first provider to attach `payload.sticker_spam_probability` if still pending. Earlier verdicts take precedence; redelivery never duplicates or refreshes entries; entries expire with report evidence.

**Private DM samples**: With `REVIEW_SECRET` set, any non-bot user can forward a message in private chat (rebuilt with origin sender, hidden name, or chat/channel ID and title; edited, unsupported-origin, or non-forward DMs are ignored).

- **Coverage check**: Checked as a low-history group post—local rules (patterns, global mention-handle blacklist, sticker lists), then durable [model classification](#model-classification) (profiles, prompt, inclusive `SPAM_THRESHOLD`, retries, failover); excludes chat/channel titles, account/source blacklists, and per-chat signature handles. On a match, replies that existing rules already intercept it (without naming the rule) and deletes the forward: local matches queue nothing; profile/model matches close the entry as `covered` (excluded from `/reviews/samples`). Failed replies keep the forward; retryable failures retry (and may repeat the reply); exhausted retries stay pending.
- **Queue and resolution**: Unmatched forwards queue as `dm_sample` with `payload.submitter` (`listed`/`unlisted`), acknowledged and enriched after the first check leaves them uncovered (keeping default `payload.spam_threshold` 0.90 for the reviewer's estimate and `payload.sticker_spam_probability` as an image hint; low model scores are expected and never disprove a sample). The reviewer judges every sample—judging `unlisted` submissions more cautiously as untrusted input—and only a `spam` verdict (`sample_recorded`, never moderating or registering anything) allows rule development. First verdict wins; every review payload records its `kind`.

**HTTP API** (enabled only when `REVIEW_SECRET` is set; authenticated via `X-Review-Secret`, otherwise 404):

| Endpoint | Behavior |
| --- | --- |
| `GET /reviews/pending` | Unresolved, unexpired entries oldest first (`limit` 1–100, default 20). |
| `POST /reviews/resolve` | Records `spam` or `not_spam` by `update_id` (404 `review not found` if unknown or expired, even before cleanup). |
| `GET /reviews/samples` | Acted listed-report samples in ascending `update_id` order (`after_update_id` cursor optional; invalid cursor returns 400). |
| `GET /reviews/instructions` | Serves deployed `INSTRUCTIONS`. |
| `GET /reviews/stickers?update_id=U` | JSON manifest with `title`, `total`, opaque `version` and `missing` (zero-based indices with no usable file handle). |
| `GET /reviews/stickers?update_id=U&index=I&version=V` | JSON with `index`, `version` and `image` (WebP, JPEG or PNG data URL). Uses a still thumbnail for animation or video. |

**Sticker reads** use only this bot's unexpired pending entries (including private samples) and acted listed samples with a retained payload. Only `payload.target.state.message.sticker.set_name` selects a set. Unknown, expired, cleared and non-sticker entries or invalid set names return 404. Supply only the indicated parameters once each. The top-level update ID is a positive decimal up to `MAX_TELEGRAM_ID`. The index runs from 0 through `total - 1`. Use canonical decimal numbers and the manifest's 64 lowercase hex version. Invalid parameters return 400, other methods 405. A version mismatch returns 409. Storage failures, invalid sets, failed downloads, unsupported image signatures and upstream failures return 503. A missing handle keeps its index and returns 503 when requested.

Each GET reads the current set once (1–200 stickers, 512 KiB response limit). Image requests also fetch at most one file descriptor (64 KiB) and one still (1 MiB), sequentially within an eight-second Telegram budget. Reads follow no redirects, return no file handles or member details, and perform no moderation, registration, resolution or storage writes. Version reflects set name, title and ordered still identities. The Worker checks file signatures without decoding pixels. Clients must decode each image and check legibility, even on HTTP 200. A corrupt or unreadable image leaves the set incomplete. Follow the [complete-set check](operations.md#read-a-sticker-set).

**Resolution effects**: `not_spam` leaves the target unchanged. `spam` replays the stored report with full listed-report authority (registering bare `/bs` sources/stickers first) without sending a Telegram acknowledgement. Admin protection, newer-`/allow` cancellation, uncertain-ban `needs_confirmation`, and retryable temporary failures (`503`, resuming from stored progress) apply identically. First verdict wins; resolution clears the stored target payload while retaining verdict and outcome until expiry.

**Rule-learning samples**: Every completed listed report (mention reply or `/bs` reply after registration) is best-effort recorded as a resolved sample with its bounded payload (no background enrichment) and outcome until report expiry. Samples drive no moderation and are not duplicated on redelivery; resolved unlisted reviews have cleared payloads and never appear in `/reviews/samples`.

## Edits and retries

Edits fence older model work for that message (classification and deletion require the current generation and an unexpired lease). Edited messages pass source/report routing without rerunning automatic account-blacklist checks. Edited low-history human messages without a reference run immediate local rules only; eligible referenced edits, established-member edits, and unmatched bot edits start fresh model classification. Durable retries preserve actual bot identity and never mute guest callers.

Webhook retries and scheduled task retries are separate; durable leases prevent repeating confirmed deletions or bans, while uncertain operations stay retryable or require manual inspection.

Within retained evidence, `/allow` fences older source registrations and moderations and cancels superseded account tasks. Membership restoration is durably claimed before calling Telegram: explicit rejection releases the claim for retry, while uncertain outcomes keep the claim for manual inspection. A newer same-group recovery, ban, or mute, or a newer authorized `/bs` by this bot in any group, supersedes an older incomplete recovery (checked atomically against pinned `/bs` reports). Completed `/allow` redelivery never undoes later moderation; `/allow` is replay protection, not a permanent allowlist, and cannot restore deleted messages.

## Stored state and privacy

D1 stores report evidence, moderation progress, bounded pending model input (including sticker `file_id` for retry, cleared on completion; image bytes are never stored), pending reviews, resolved listed-report samples, message index rows (IDs, timestamps, eligibility—no message text), persistent mature-message counters, and long-lived source, account, sticker, and mention-handle blacklists (global and per-chat signature handles). Pinned `/bs` report evidence preserves source IDs; expiry (`RETENTION_SECONDS` in `src/anti_fwd_spam/evidence.py`) never removes long-lived blacklists.
