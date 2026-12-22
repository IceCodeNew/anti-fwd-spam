# Message processing and reporting

This is the bot's behavior contract for authenticated Telegram updates. Deployment lives in [setup](setup.md); routine operations in [operations](operations.md); development guidance in [CONTRIBUTING.md](../CONTRIBUTING.md).

## Scope and authorization

The Worker accepts authenticated Telegram `message` and `edited_message` updates at `POST /webhook` and rejects invalid content without moderation. Private messages are ignored except for supported commands and listed-reporter sample forwards. A forwarded message is never a command in any chat type because Telegram preserves original command entities on forwards.

A **listed reporter** is a configured user ID or sender-chat ID in `REPORTER_IDS`. Sender-chat identities are evaluated alone (compatibility `from` never authorizes them); ordinary users must be genuine non-bot senders. Authorization is rechecked on every delivery and retry.

- **Listed `/bs`** runs before automatic filtering:
  - `/bs @username` registers the named source (if resolvable) without moderating any reply target, and always registers the lowercase handle in the global mention-handle blacklist. Registrable handles have 4–32 ASCII letters, digits, or underscores. Naming this bot's or the issuer's own handle is refused.
  - `/bs https://t.me/addstickers/<set_name>` registers the sticker set.
  - Bare `/bs` reply registers the target's inline bot, or its actual bot sender when there is no inline bot (never mentioned handles), and applies Action 2 to the target and registered source only after registration succeeds. Guest callers are neither sources nor targets.
- **`/allow @username` or `/allow <account ID>`** (original supergroup message only; edits, private chats, and basic groups do nothing):
  - Authorized for listed reporters or supergroup owners/administrators (admin status never authorizes `/bs`).
  - Restores access in that supergroup: unbans a kicked account or lifts personal restrictions without changing group defaults. Telegram confirmation precedes blacklist removal.
  - Listed reporter `/allow` also removes the account from this bot's account blacklist and the shared source blacklist. Unlisted owner/admin `/allow` restores access in that supergroup only and leaves all blacklists intact.
  - Never changes ordinary members, admins, other groups, other bots' account lists, sticker lists, or mention-handle lists.
  - Recorded usernames are verified against the account's current profile before first resolution, then pinned on retry; unresolved, renamed, or ambiguous identities require the numeric ID.
- **`/ban` or `/ban@bot_username`** (original, argument-free text reply to a [single-member join notice](#joining-accounts) in the same supergroup; no edits, forwards, captions, private chats, or basic groups):
  - Authorized for listed reporters (taking precedence over admin status) and supergroup owners/administrators (local to their supergroup only). Never registers a source, and never bans the bot, the issuer, or any group owner/admin.
  - A reply starting with `/ban` (including followed by punctuation) in text or caption never triggers a mention report against the original author or join-notice inviter; longer names like `/banner` follow normal mention rules.
  - A local `/ban` stays local even if an initial admin lookup fails and the issuer later joins `REPORTER_IDS`. A newer same-group `/allow` cancels a pending local ban; an `/allow` in another group does not.
- **Unlisted reports**:
  - An unlisted bare `/bs` reply or unlisted reply mentioning the bot (including `/ban @bot_username` on an ordinary message) saves evidence, queues the report for external review, and stops routing without registering sources or punishing anyone.
  - An explicit unlisted `/bs <arg>` continues through ordinary filtering.
- **Target & self-exclusion**: a report target must be a valid message in the same group (not a forum topic creation message). Any report or source command targeting the issuer's own message or account does nothing; the same exclusion applies to every subject of a listed or replayed report.

## Routing order

New group messages follow this order:

1. Validate the authenticated webhook update.
2. Dispatch authorized commands (`/ban`, `/allow`, listed `/bs`) before automatic filtering.
3. Route `new_chat_members` notices to independent per-member join checks (never the inviter).
4. Match explicit source identities and account blacklists.
5. Index eligible messages for history cleanup, then handle reply reports and remaining commands.
6. Apply local filtering:
   - Low-history humans (below 10 mature observations): current-message text, nickname, contact-name, maintenance regexes, mention-handle blacklist (skipped for listed reporters), then sticker-list (non-reply only) and own/contact profile checks.
   - Established humans (≥10 mature observations): sticker-list (non-reply only), no direct regex or mention-handle punishment; unmatched messages go to the model.
   - Actual bots (including guest bots): local rules on their own message (even when replying), then model classification if unmatched.
7. Queue model classification for remaining eligible input.
8. Leave unmatched or below-threshold messages unchanged.

```mermaid
flowchart TD
    A[Authenticated update] --> B{Supported command?}
    B -->|Listed /bs, /ban, /allow| C[Reporter-privileged command]
    B -->|Unlisted supergroup admin /ban, /allow| C2[Local supergroup action only]
    B -->|No| D{Group message?}
    D -->|No| E[Ignore except commands/DM samples]
    D -->|Yes| S{Join notice?}
    S -->|Yes| T[Check each joiner independently]
    T --> U{Blacklisted or profile ad?}
    U -->|Yes, unprotected| V[Ban joiner & delete notice]
    U -->|No or protected| Q[No change]
    S -->|No| F[Source & account blacklists]
    F -->|Source| G[Action 1 sender + Action 2 source]
    F -->|Account| H[Action 2 account]
    F -->|None| I[Index eligible message]
    I --> J{Reply report?}
    J -->|Trusted| K[Action 2 reported sender]
    J -->|Unlisted| L[Save evidence & queue review]
    J -->|No| R{Actual bot sender?}
    R -->|Yes| O[Local rules on own message]
    R -->|No| M{≥10 mature observations?}
    M -->|No| W[Local regex, mention-handle, sticker, profile]
    M -->|Yes| Y[Sticker list only]
    W -->|Match| P[Action 1 sender]
    W -->|None| N[Model with bounded context]
    Y -->|Match| P
    Y -->|None| N
    O -->|Match| P
    O -->|None| N
    N -->|Score ≥ threshold| P
    N -->|Below or unavailable| Q
```

Low-history regex filtering is intentionally stricter and may match warnings or verbatim examples; operators recover accounts with `/allow`. Referenced advertisements, reference-author profiles, and guest caller metadata never count as current-sender regex evidence (except the narrow sexual-resource endorsement rule below, which never targets the referenced author). A forum topic attachment without an explicit reply is not a reference. Unavailable biographies remain unknown and do not block classification.

## Moderation decision map

Source identities are the actual bot sender, inline bot (`via_bot`), and visible forwarded bot origins—never compatibility `from` on `sender_chat` or guest caller metadata. Source matches process sender and each listed source independently; when a direct bot is both sender and source, Action 2 targets that bot.

```mermaid
flowchart LR
    A[Trigger] --> B{Type}
    B -->|Registered source| C[Sender: Action 1]
    B -->|Registered source| D[Source bot: Action 2]
    B -->|Trusted reply report| E[Reported account: Action 2]
    B -->|Local rule, sticker, or model| F[Current sender: Action 1]
    B -->|Joiner match| M[Joiner: Action 2 + delete notice]
    G[Unlisted report] --> H[Evidence & review queue]
    C & F --> I{Admin/owner/anon group?}
    I -->|Yes| J[Protected]
    I -->|No| K[Delete msg; mute human if supported]
    D & E & M --> L[Ban & clean eligible history]
```

## Moderation outcomes

### Action 1: remove current message and mute humans

Local rules, sticker matches, and model spam verdicts use Action 1. The bot deletes only the triggering message and permanently restricts human senders in supergroups (basic groups support deletion only). For actual bot senders, it deletes only the current message. Action 1 never registers sources, adds account-blacklist entries, bans bots, cleans history, or affects other groups, and never targets guest callers, referenced authors, or bots merely named in text. Group owners, administrators, and anonymous group identities are protected.

### Action 2: ban account and clean eligible history

Trusted reply reports, explicit source reports, matching joiners, and `/ban` use Action 2. The bot bans the target (preventing rejoin), cleans eligible indexed messages in that group, and adds the account to this bot's cross-group blacklist after confirmation—except local `/ban` by an unlisted owner or administrator, which leaves all blacklists unchanged. When Telegram permits, the bot deletes an explicitly reported message independently of the ban outcome (including for reported administrators, who remain protected from bans and history cleanup). For `/ban`, it removes the join notice only after confirming the ban. Action 2 never treats a source bot as the sender's history unless both accounts are explicitly reported.

## Joining accounts

A new `new_chat_members` notice in a supergroup checks each unique joined member independently (skipping the moderation bot and never classifying/indexing the inviter). Edited join notices and other service events do not trigger join checks.

Account and source blacklists apply immediately. Otherwise, human joiners' bounded nickname and available biography are checked against profile-safe local rules and (when configured) the separate joining-profile model scope (`JOIN_PROFILE_INSTRUCTIONS`). Unlisted bots skip profile classification. A clear offer/recruitment in nickname or bio suffices; isolated keywords, emoji, ordinary self-descriptions, warnings, reports, analysis, or ads only in linked targets do not.

Automatic matches permanently ban only the matching member, add them to the account blacklist after confirmation, clean their eligible history, and remove the notice (each member has independent task/progress records; retrying notice deletion never repeats a confirmed ban). Admins and owners remain protected.

## Member maturity

An **established member** has 10 qualifying messages in this group that naturally expired from the history index (scoped by bot, group, and account; capped at 10; missing counters start at 0). Only new human-authored content qualifies—bots, chat identities, commands, reply reports, service events, edits, and duplicates never earn or refresh credit.

Automatic moderation disqualifies the triggering observation before deletion while keeping its dedup key. Confirmed history cleanup keeps ineligible tombstones until expiry so replay cannot re-credit. Expiry credits and deletes the exact same bounded batch in one transaction (retry cannot double-credit). `MESSAGE_WINDOW_SECONDS` in `src/anti_fwd_spam/evidence.py` sets the aging window.

## Local filtering

Local filtering runs before model classification for low-history humans and actual bots, including on replies. General patterns check authored text, captions, shared contact display names, and sender nicknames; deferred profile checks inspect available sender and contact biographies. Maintenance notices and full-field templates inspect current text and captions only (never profiles, contacts, or references).

| Category | Matching conditions |
| --- | --- |
| Contact solicitation | `@` handle (5–32 ASCII word chars) + whitespace + `campaign_\d+`; or `看头像`, optional space/`加`, then `Q`/`q`/`扣`/`扣扣` not followed by Latin or CJK (`U+4E00`–`U+9FFF`). |
| Repeated symbols | ≥4 💰 or ≥4 🔴 (not mixed) across current text, caption, sender/contact display names, and inline-button labels combined (excluding button URLs/callback data and references). Deferred profile checks apply per profile string. |
| Sexual solicitation | `(极品\|新人\|童颜\|嫩)小?萝莉(?!塔)`; `(萝莉\|约炮\|包夜\|外围\|楼凤)(上门\|包夜\|资源)`; resource lures `限时免费看禁忌资源`, `万能检索` + `千万用户` (≤128 chars, either order), or `点我搜索` + `偷拍/直播/福利姬/内射/狂草/资源` (≤128 chars, either order); or ≥3 distinct list features starting within 384 chars (`酒店偷拍`, `情侣实时直播`, `校花白虎`, `媚黑国女`, `福利姬.{0,24}免费看`, `限时免费搜索`, `暴力强奸`, `万能检索`). Up to 4 non-word/underscore separators between phrase characters; selected traditional/variant spellings (`禁禁`, `拥户`, `福利鸡`) accepted. |
| Sexual-resource endorsement | Complete current text+caption is `射了` (optional outer space and trailing `。`/`！`/`!`/`…`) AND direct reply text/caption or first 1024 chars of quote contains `成人.{0,12}私密写真`, `色情资源.{0,16}(完整版\|进频道\|私聊\|观看\|下载)`, or `[粉嫩]穴.{0,8}萝莉` AND that reference or its visible source name contains `资源`. Warning/report wording in the reference does not exempt. No nested replies, profiles, contacts, or media inspected. |
| Attack services | (`ddos`/`cc` word-bounded, case-insensitive, or `攻击测试`) + `攻击` + (`接`/`打死`/`打穿`/`日死`/`日穿`). |
| Advertising distribution | `广告代发` (0–2 non-word/underscore separators between chars) or `代发` + (`24\s*(小时\|h)`/`全天`, case-insensitive). |
| Bulk sales & direct supply | `(批量\|源头)(出售\|出手\|直出\|直发\|直卖)`. |
| Income | `(日\W*[赚收撸入])` + (`洗米`/`洗钱`/`手\W*速\W*快`/`来`/`莱`). |
| People-lookup service menu | ≥2 distinct service categories in one inspected field, in any order: locating people (`定位找人`/`查人定位`/`找人定位`), judicial freezing/unfreezing (`司法冻结`/`冻结解封`), and household-registry records (`全家户籍`/`户籍资料`). A single category alone does not match. |
| Exact phrase | Whole field equals `只吸引对的人`. |
| Group migration notice | Current text/caption only: same-sentence claim that a group/channel is disabled/moved/replaced followed by a request to join/click a new destination (unless negated with `不要`/`别`/`勿`/`请勿`/`禁止`). |
| `/start` trigger template | Whole current text/caption: `/start` + digits (incl. fullwidth) + ≥2 `@...bot` handles (5–32 ASCII word chars ending in `bot`, case-insensitive). |
| Bot-mention-only template | Whole current text/caption: ≥1 whitespace-separated `@...bot` handles. Never matches when every handle is this bot's own handle (summon/report), though other rules (names, buttons, repeated symbols, sources) still apply. |
| Bulk-ad offer template | Whole current text/caption: obfuscated bulk-ad offer with `@handle`. **Model-gated**: queued for model classification rather than local deletion. |

Co-occurrence (`+`) matches within one field in any order across line breaks; adjacent components keep order. Local rules do not exempt warnings or quotes in current text (only the sexual-resource endorsement rule uses a direct reference).

**Mention-handle blacklist**: The bot matches Telegram `mention` entities or `text_mention` usernames (case-insensitive) in current text and captions only (never plain text, references, biographies, or nicknames). A match follows the same maturity, bot, and Action 1 path as local regexes, is skipped for listed reporters regardless of history, never punishes the named account, and is removed only through manual D1 deletion.

**Campaign signatures** (`campaign_` marker, `/start` trigger, and model-gated bulk-ad template): after a qualifying deletion (never for listed reporters, protected admins, established members, already-deleted messages, failed deletions, or below-threshold/unavailable bulk-ad model results), the bot best-effort records each `mention`/`text_mention` inside the matched text (excluding this bot) into the per-chat signature-handle list—provided the handle ends in `bot`, resolves via Telegram, is not a member/restricted/admin of the chat, and there are ≤4 candidates. Per-chat handles match like `/bs` handles in that chat only; `/bs` handles apply globally.

A permitted local match ends model classification.

## Model classification

Optional GPT-6 Luna Decisions classification is enabled by any configured key in `MODEL_PROVIDERS` (`src/anti_fwd_spam/constants.py`; see [provider setup](setup.md#optional-model-provider)). When enabled, the bot sends bounded current-message content (text, caption, entities, contact card name, visible rich text/checklist/poll/inline-button text and URLs—excluding media IDs and callback data), sender nickname, selected profile data, and source-separated reference context (`reference_origin`: `in_group` or `external`). For current-message stickers (including custom emoji), it also sends a still WebP/JPEG/PNG image (static sticker file or animated/video thumbnail, ≤1 MiB via `MAX_STICKER_FILE_BYTES` in `src/anti_fwd_spam/telegram.py`; referenced stickers are never fetched; unavailable images fall back to text context).

All providers share two static prompts in `src/anti_fwd_spam/rules.py` without conditional hints: `INSTRUCTIONS` (messages) and `JOIN_PROFILE_INSTRUCTIONS` (joining profiles).

**Wire & retry contract**:
- Experiential, OpenAI, and Vercel use native Decisions (`answers`: single `{type: "predicate", name: "spam", probability}`); OpenRouter uses System One Noul (`answers.spam`: `{type: "noul", noul}`).
- Only a finite number in `[0, 1]` can support punishment; malformed envelopes, refusals, wrong types, extra native answers, or non-finite values never punish and end classification immediately (no score shopping across providers).
- Transport errors and retryable HTTP failures use durable retries (`RETRY_DELAYS` in `src/anti_fwd_spam/tasks.py`); permanent provider rejections may rotate to an untried provider. Total shared budget is 4 attempts across all providers. Exhaustion or unavailability leaves the message/joiner unchanged.

**Thresholds**: inclusive `ESTABLISHED_SPAM_THRESHOLD` (0.95) for established human members (including edits); inclusive `SPAM_THRESHOLD` (0.90) for all other messages and join checks (`src/anti_fwd_spam/constants.py`). Qualifying message scores trigger Action 1; qualifying joiner scores trigger the join ban.

**Semantic boundaries** (authoritative prompt in `INSTRUCTIONS`):
- **Author intent & exemptions**: only current-sender supply, promotion, recruitment, or direct prompt-injection attempts (commanding the evaluator to ignore rules or force a score) count as spam. Ordinary discussion, questions, personal experience, legitimate jobs/casting, warnings, reports, and sample analysis (including when stated in captions or sibling inline buttons, even with a numeric body) are non-promotional—unless paired with an independent offer. Model labels do not inherit local regexes; opaque IDs, repeated emoji, isolated keywords/links/handles, or profile text alone never suffice.
- **Supply & offers**: listing available goods/services with features, inventory, or warranty (including sales buttons, visible contact-card names such as spendable counterfeit cash or tax-free device pitches, wholesale API/model offers, or per-item resale-profit promises) counts as promotion without requiring prices, sale verbs, or contacts.
- **Recruitment & lures**: covers high-earnings/task/gift-brushing/card-redemption/CPS-affiliate/paofen/laundering/payment-code/homophone-or-transliterated collect-funds recruitment (with daily-earnings or prosperity hooks), cross-border group-branded recruitment, vague no-detail extras/actor casting, profanity-wrapped income/lending pitches directed at the sender, generic group-migration/curiosity lures lacking concrete learning/collaboration purpose, privacy-scare/doxxing link lures, and sexual offers (including obfuscated spellings, body/deposit/in-person cues, or sticker lettering).
- **References**: source-separated. Quoted/replied ads alone do not punish the current sender, except: (1) endorsing/encouraging contact or supplying a recruitment contact for an advertising reference; (2) external quotes (`reference_origin == "external"`) paired with near-empty current text (importing the ad) or profanity/exclamation earnings brags; (3) exact approving reaction `射了` to a visible sexual-resource ad (excluding questions like `射了？` or non-ad contexts).

## External review of unlisted reports

Valid unlisted reports (mention replies and bare `/bs` replies) queue an entry in D1 carrying reporter/target IDs, bounded model input (no media IDs), and `payload.spam_threshold` (recorded at enqueue time; preserved on enrichment/redelivery; 0.90 default for private samples or legacy rows). After the webhook responds, background enrichment adds the same profile lookups classification uses, and—for newly queued sticker reports when a model provider is configured—runs one single-attempt classification against the first provider to attach `payload.sticker_spam_probability` if still pending. Verdicts recorded earlier close the review normally. Redelivery never duplicates or refreshes entries; entries expire with report evidence.

**Private DM samples**: when `REVIEW_SECRET` is configured, a listed reporter can forward a message to the bot in private chat to queue a `dm_sample` entry (origin sender bounded input; hidden origin keeps visible name; chat/channel origin keeps chat ID and title), enriched in background and acknowledged in DM. Every payload records its `kind`. Resolving a sample records `sample_recorded` (spam) or `kept` (not_spam) and never moderates or registers anything. Unlisted, edited, unsupported-origin, or non-forward DMs (other than commands) are ignored.

**HTTP API** (enabled only when `REVIEW_SECRET` is set; authenticated via `X-Review-Secret`, otherwise 404):
- `GET /reviews/pending`: unresolved, unexpired entries oldest first.
- `POST /reviews/resolve`: records `spam` or `not_spam` by `update_id` (404 `review not found` if unknown/expired, even before cleanup, enabling safe probes).
- `GET /reviews/samples`: acted listed-report samples (see below).
- `GET /reviews/instructions`: serves deployed `INSTRUCTIONS`.

**Resolution effects**: `not_spam` leaves target unchanged; `spam` replays the stored report with full listed-report authority (including bare `/bs` source/sticker registration first), without sending an acknowledgement. Admin protection, newer-`/allow` cancellation, uncertain-ban `needs_confirmation`, and retryable temporary failures (`503`, resuming from stored progress) apply identically. First verdict wins; resolution clears the stored target payload while keeping verdict/outcome until expiry.

## Rule-learning samples from listed reports

Every completed listed report (mention reply or `/bs` reply after registration) is best-effort recorded as a resolved sample in the review store with its bounded payload (no background enrichment) and outcome, retained until report expiry. Samples drive no moderation and are not duplicated on redelivery.

`GET /reviews/samples` returns samples in ascending `update_id` order (`after_update_id` cursor optional; invalid cursor returns `400`). Resolved unlisted reviews have cleared payloads and never appear here.

## Edits and retries

Edits fence older model work for that message (classification and deletion require current generation and unexpired lease). Edited messages pass source/report routing without rerunning automatic account-blacklist checks. Edited low-history human messages without a reference run immediate local rules only (no fresh profile classification); eligible referenced edits, established-member edits, and unmatched bot edits start fresh model classification. Durable retries preserve actual bot identity and never mute guest callers.

Webhook retries and scheduled task retries are separate; durable leases prevent repeating confirmed deletions or bans, while uncertain operations stay retryable or require manual inspection.

Within retained evidence, `/allow` fences older source registrations/moderations and cancels superseded account tasks. Membership restoration is durably claimed before calling Telegram: explicit rejection allows retry, while uncertain outcome or lost checkpoint keeps the claim for manual inspection. A newer same-group recovery, ban, or mute, or a newer authorized `/bs` by this bot in any group, supersedes an older incomplete recovery (checked atomically against pinned `/bs` reports). Completed `/allow` redelivery never undoes later moderation; `/allow` is replay protection, not a permanent allowlist, and cannot restore deleted messages.

## Stored state and privacy

D1 stores report evidence, moderation progress, bounded pending model input (including sticker `file_id` for retry, cleared on completion; image bytes are never stored), pending reviews, resolved listed-report samples, message index rows (IDs, timestamps, eligibility—no message text), persistent mature-message counters (scoped IDs and capped count), and long-lived source, account, sticker, and mention-handle blacklists (global and per-chat signature handles). Pinned `/bs` report evidence preserves source IDs; expiry never removes long-lived blacklists. Retention and cleanup are implementation-owned; keep exports and member data private.
