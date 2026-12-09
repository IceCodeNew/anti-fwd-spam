# Message processing and reporting

This is the bot's stable behavior contract. It describes what Telegram users and trusted operators can expect from an authenticated update. Deployment steps belong in [setup](setup.md); routine operations belong in [operations](operations.md); development and extension guidance belongs in [CONTRIBUTING.md](../CONTRIBUTING.md).

## Scope and authorization

The Worker accepts authenticated Telegram `message` and `edited_message` updates at `POST /webhook`. Invalid content is rejected without moderation. Private messages are ignored except for supported commands.

A reporting identity is either a configured user ID or a configured sender-chat ID. The Worker evaluates a sender-chat identity on its own; a compatibility `from` field cannot authorize it. An ordinary user must be a genuine non-bot sender whose ID is configured. Authorization is checked again on redelivery and retry.

- A listed `/bs` command is handled before automatic filtering. `/bs @username` registers the named source without immediately moderating a reply target. A bare `/bs` reply registers the target's inline bot, or its actual bot sender when there is no inline bot. Registration must succeed before the target and the registered source receive Action 2. The guest caller is not a source or a moderation target. Sticker registration and target validation apply.
- A listed `/allow @username` or `/allow <account ID>` in a supergroup removes the selected account from this bot's account blacklist and from the shared source blacklist, and restores its access there. A kicked account is unbanned. A restricted member's personal restrictions are lifted without changing group-wide defaults. Telegram restoration confirmation precedes blacklist removal. An `/allow` issued by an owner or administrator of that supergroup restores access there only. The allow decision is recorded the same way, but the account and source blacklist entries remain. The account is still moderated on sight everywhere else. Only a listed reporter's `/allow` removes those entries. Ordinary members, administrators, other groups' bans and restrictions, other bots' account entries, and sticker lists are unchanged. Recorded usernames are checked against the account's current profile before the first resolution, then stay pinned on retry; unresolved, renamed or ambiguous identities require the numeric ID. `/allow` may be issued by the same configured reporting identities as `/bs`, or, with the narrower effect above, by an owner or administrator of the supergroup where it is issued. Administrator status alone never authorizes `/bs`. Edited, private-chat and basic-group forms do not change state.
- An unlisted bare `/bs` reply to a valid group target records evidence and queues the report for external review, but does not register a source or punish an account.
- An unlisted reply that mentions the bot records evidence, queues the report for external review, and ends routing.
- An explicit unlisted `/bs` argument continues through ordinary filtering instead of registering a source.
- A report target must be a valid message in the same group. A forum topic's creation message is not a target.
- A report or source command aimed at the issuer's own message or account changes nothing: it is not queued, registered or moderated. The same exclusion applies to every subject of a listed or replayed report, so the reporting tools cannot ban or blacklist the person using them.

## Routing order

For a new group message, processing follows this order:

1. Validate the update and the authenticated webhook request.
2. Dispatch authorized commands before automatic filtering.
3. Route a join notice to independent checks of its new members, rather than to its inviter.
4. For other messages, match explicit source identities and account blacklists.
5. Index an eligible message for possible later history cleanup, then apply reply reports and remaining command handling.
6. For human senders below the mature-message threshold, apply all current-message text, nickname, contact-name and maintenance regexes before model classification, with or without a reference. Established senders use the model for regex matches. Sticker checks keep their reference boundary. Bot senders use local rules first, followed by model classification when unmatched.
7. Queue model classification for the remaining eligible input.
8. Leave the message unchanged when no rule or model decision reaches the configured threshold.

```mermaid
flowchart TD
    A[Authenticated Telegram update] --> B{Supported command?}
    B -->|Listed /bs or /allow| C[Authorize and handle command]
    B -->|No| D{Group message?}
    D -->|No| E[Ignore, except commands]
    D -->|Yes| S{New members notice?}
    S -->|Yes| T[Check each joined account independently]
    T --> U{Listed account/source or profile advertisement?}
    U -->|Yes, unprotected| V[Permanently ban joined account and remove notice]
    U -->|No or protected| Q[Leave member unchanged]
    S -->|No| F[Match source and account blacklists]
    F -->|Source match| G[Action 1 on sender and Action 2 on source]
    F -->|Account match| H[Action 2 on account]
    F -->|No blacklist match| I[Index eligible message]
    I --> J{Reply report?}
    J -->|Trusted| K[Action 2 on reported sender]
    J -->|Unlisted| L[Save evidence and queue for review]
    J -->|No report| R{Actual bot sender?}
    R -->|Yes| O[Local rules on current message]
    R -->|No| M{Ten naturally matured observations?}
    M -->|No| W[Current-message regex checks, including replies]
    W -->|Match| P[Action 1 on current sender]
    W -->|No match| X[Sticker list and own-profile checks]
    M -->|Yes| Y[Sticker list, no direct regex punishment]
    X -->|Local match| P
    X -->|No match| N[Model with bounded current and reference context]
    Y -->|Sticker match| P
    Y -->|No match| N
    O -->|Match| P[Action 1 on current sender]
    O -->|No match| N
    N -->|Spam at threshold| P
    N -->|Below threshold or unavailable| Q[Leave message unchanged]
```

A human sender's mature-message count selects one policy for all text and profile regexes. Below the threshold, a match can trigger Action 1 before model classification. The match may be in current text, caption, nickname, contact name, or an available own or contact biography, including on replies and quotes. This low-history policy is intentionally stricter, and it may also match warnings or exact examples; operators can recover the account with `/allow`. At or above the threshold, regex matches are evidence for the model rather than direct punishment. Source-separated reference context remains available to the model.

Referenced advertisements alone, reference-author profiles and guest caller metadata never count as current-sender regex evidence. The narrow sexual-resource endorsement rule requires an exact current reaction as well as visible reference context. It never treats the referenced author as a moderation target. Command and reply-report routing takes precedence. A campaign-like text match neither registers its named bot as a source nor punishes that bot or the referenced author. Human reference messages bypass sticker-list checks; this membership policy does not broaden sticker enforcement.

Actual bot senders, including guest bots, undergo local checks on their own message even when replying. Unmatched messages enter model classification with the bot's own nickname, authored content and available profile, plus source-separated reference context. An unavailable biography remains unknown and does not prevent classification. A local or model content match deletes only the current message, without registering a source, muting or banning the bot, or cleaning history. Global source registration requires an authorized `/bs` command. Administrators remain protected. Guest caller metadata is neither model evidence nor a moderation target. Referenced content never substitutes for the current sender's content or identity. A forum topic attachment that is not an explicit reply does not count as a reference.

## Moderation decision map

The two moderation actions have different targets. Source identities include the actual bot sender, an inline bot, and visible forwarded bot origins. A compatibility `from` attached to `sender_chat` and guest caller metadata are never source identities. A source match handles the sender and each listed source independently. When a direct bot is both sender and source, Action 2 targets that same bot, not its caller. A trusted report handles the explicitly reported account; an automatic content match handles only the current sender.

```mermaid
flowchart LR
    A[Moderation trigger] --> B{Trigger type}
    B -->|Registered source| C[Current sender A: Action 1]
    B -->|Registered source| D[Source bot B: Action 2]
    B -->|Trusted reply report| E[Reported account A: Action 2]
    B -->|Local rule, sticker, or model decision on a message| F[Current sender A: Action 1]
    B -->|Joined account match| M[Joined member: Action 2 and notice removal]
    G[Unlisted report] --> H[Evidence and review queue]
    C --> I{Protected administrator or owner?}
    F --> I
    I -->|Yes| J[Keep message/account protected]
    I -->|No| K[Delete current message; mute human when supported]
    D --> L[Ban and clean eligible indexed history]
    E --> L
    M --> L
```

## Moderation outcomes

### Action 1: remove the current message and mute humans

Local rules, sticker matches, and model spam matches use Action 1. The bot removes only the triggering message and permanently restricts a human sender when Telegram supports that operation. For an actual bot sender, it only deletes the current message. Automatic content matches do not register sources, add account-blacklist entries, ban bots, clean history, or affect other groups. Only authorized `/bs` commands write the global source blacklist; later source matches follow the independent Action 2 path. Guest callers, referenced authors and bots merely named in text are not moderation targets. Basic groups support deletion but not permanent mute.

Group owners, administrators, and messages sent as a group's anonymous identity are protected from automatic Action 1. A valid trusted report may still delete an explicitly reported administrator message.

### Action 2: ban an account and clean eligible history

Trusted reply reports, explicit source reports, and matching joined accounts use Action 2. The bot bans the selected account when allowed, prevents rejoining, and removes eligible indexed messages in that group. A reported target message is deleted independently of the ban result when Telegram permits it. Confirmed bans add the account to the bot-scoped account blacklist.

Action 2 never treats the source bot as the sender's history unless the command explicitly reports both accounts. Target administrators remain protected from automatic bans and history cleanup.

## Joining accounts

A new `new_chat_members` service notice in a supergroup checks each joined account independently. The inviter or service-message actor is neither classified nor indexed as a joiner. Duplicate member identities are processed once, and the moderation bot itself is skipped. Edited join notices and other service events do not create join checks.

Account blacklists and registered bot sources apply to joined accounts even before they speak. Otherwise, the bot checks a human joiner's own bounded nickname and available biography against the profile-safe local rules. When configured, it also checks them against a separate model profile-advertising scope. A nickname or biography that clearly solicits services, goods, sexual offers, cryptocurrency trades, or recruitment can be sufficient without an authored message. Isolated keywords, emoji, student identities, ordinary self-description, warnings, fictional dialogue, or advertisements in linked targets alone are insufficient. Research, analysis, warnings, and reports about an offer do not establish that the member is making that offer. Unknown profile fields are not evidence of spam. Unlisted bots do not enter profile classification.

A match permanently bans only that joined account, prevents rejoining, and records the confirmed ban in the bot-scoped account blacklist. It also removes the shared join notice and cleans eligible indexed history of that account, not the inviter. Normal co-joiners stay in the group; administrators and owners remain protected. A confirmed ban is not repeated when notice deletion needs retry. Each member has an independent durable task and moderation subject, so one failed lookup, decision, or action does not overwrite another's progress.

## Member maturity

Established membership means this bot has observed ten qualifying messages in this group that reached natural expiry in its history index. The persistent counter is scoped by bot, group and account, and it saturates at ten. It is not Telegram's complete lifetime history or a guarantee of benign intent. Missing counters start below the threshold, and observations stored without activity eligibility never earn credit.

New human-authored content can qualify. Bots, chat identities, commands, reply reports, service events, and edit-only observations do not earn credit. Duplicate delivery and edits do not refresh a message's age or upgrade its eligibility. Automatic moderation disqualifies the triggering observation before deletion, while retaining its deduplication key. Confirmed history cleanup retains ineligible removal tombstones until natural expiry, excludes them from later cleanup queries, and prevents replay from reintroducing credit. Only natural expiry earns credit, never receipt or moderation deletion.

Expiry aggregates credit and deletes exactly the same bounded set of observations in one transaction. A failed batch does neither, and retry cannot credit twice. The history window owned by `MESSAGE_WINDOW_SECONDS` in `src/anti_fwd_spam/evidence.py` is also the account-farming delay: shortening it changes how quickly an account can establish trust. Telegram's Bot API does not expose historical join time. This policy relies on aged observations, not a claim of verified continuous membership for 24 hours.

## Local filtering

Text and profile regex checks run before model classification for low-history human senders and for actual bot senders, with or without a reference. General local patterns inspect authored text, captions, shared contact display names, and sender nicknames. Deferred profile checks inspect the available sender and contact-account biographies after the Telegram lookups. A narrow sexual-resource endorsement rule combines an exact current reaction with a visible direct reference, as specified below. A separate maintenance pattern checks only the current text and captions. It matches a same-sentence claim that a group or channel is disabled, moved, or replaced, followed by a request to join a new destination. Administrators are protected before Action 1, so ordinary administrator notices remain intact.

Local patterns are grouped by content:

| Category | Matching conditions |
| --- | --- |
| Contact solicitation | An `@` handle of 5 to 32 ASCII letters, digits or underscores, whitespace, then `campaign_` and digits; or `看头像`, optional whitespace and `加`, followed by Q/q/扣/扣扣, not immediately followed by a Latin letter or a character in U+4E00 to U+9FFF. |
| Repeated symbols | At least four 💰 or at least four 🔴 across current text, caption, sender and contact display names, and inline-button labels combined, ignoring intervening text and field or row boundaries. Different symbols do not combine toward the threshold. URLs and callback data in button metadata and referenced messages or keyboards do not contribute. Deferred profile checks apply the same rule to each available profile string. |
| Sexual solicitation | `极品`/`新人`/`童颜`/`嫩` followed by optional `小` and `萝莉` (not followed by `塔`); or any of `萝莉`/`约炮`/`包夜`/`外围`/`楼凤` immediately followed by `上门`/`包夜`/`资源`. Individual type or offer words do not suffice. Alternatively, resource-search lures: the distinctive promise `限时免费看禁忌资源` (also within top or bottom link banners); or `万能检索` plus `千万用户`; or `点我搜索` plus any of `偷拍`/`直播`/`福利姬`/`内射`/`狂草`/`资源`. The two-phrase combinations match in either order across lines, with at most 128 intervening characters. Alternatively, three distinct list features starting within 384 characters of the first feature match: `酒店偷拍`, `情侣实时直播`, `校花白虎`, `媚黑国女`, `福利姬` followed within 24 characters by `免费看`, `限时免费搜索`, `暴力强奸`, and `万能检索`. Repeating only one or two features does not meet the three-feature condition. Phrase characters permit up to four non-word characters or underscores between them, including whitespace, zero-width characters, variation selectors, emoji, and full or halfwidth punctuation. Selected traditional spellings and `禁禁`/`拥户`/`福利鸡` variants are accepted. Isolated sensitive words do not suffice. |
| Sexual-resource endorsement | The complete current text and caption, joined when both are present, is `射了` with optional outer whitespace and trailing `。`, `！`, `!` or `…`. A direct reply's text or caption, or the first 1024 characters of a quote, must also contain 成人 followed within 12 characters by 私密写真, 色情资源 followed within 16 characters by 完整版/进频道/私聊/观看/下载, or 粉/嫩 plus 穴 followed within eight characters by 萝莉. That same reference or its visible source name must contain 资源. Warning, report or analysis wording in the reference or its source name does not exempt a match, including when a quote selects part of a visible direct reply. No nested replies, current or reference biographies, shared contacts or media are inspected. |
| Attack services | Any of DDOS/CC/`攻击测试`, plus `攻击`, plus any of `接`/`打死`/`打穿`/`日死`/`日穿`. DDOS/CC are case-insensitive and cannot be embedded in other Latin words. `攻击测试` itself satisfies `攻击`; it is not a testing exemption. |
| Advertising distribution | `广告代发` with zero to two non-word characters or underscores between adjacent characters; or `代发` plus `24小时`/`24h`/`全天` (case-insensitive, allowing whitespace after `24`). |
| Bulk sales and direct supply | `批量` or `源头` immediately followed by any of `出售`, `出手`, `直出`, `直发`, or `直卖`; no product suffix or whole-field restriction. |
| Income | Any of `日赚`/`日收`/`日撸`/`日入` plus any of `洗米`/`洗钱`/`手速快`/`来`/`莱`. Non-word separators, including invisible characters, are allowed within `手速快` and between `日` and its income verb. |
| Exact phrase | `只吸引对的人` as the exact whole field, without surrounding whitespace or punctuation. |

Co-occurrence (`plus`) is within one inspected field, in any order and across line breaks, subject to each rule's stated distance bound. Adjacent phrase components retain their stated order. Group migration notices remain a separate current-text and caption-only category, as described above. Repeated-symbol matching uses the same authority and member-maturity protections as other local matches; actual bots receive deletion only, and guest callers are not moderation targets. Other text and profile regexes do not inspect button labels or combine fields.

These local rules do not exempt warnings, questions or quoted wording embedded in the current sender's own text. A low-history human can therefore receive Action 1 for such discussion; `/allow` restores access but cannot restore a deleted message. Established humans receive semantic model classification instead. Text contained only in a Telegram reply or quote cannot trigger local matching. Only the sexual-resource endorsement rule uses a direct reference to qualify an exact current reaction. A warning, report, ordinary question or longer current discussion cannot match its reaction pattern.

A separate full-field trigger template matches `/start`, a numeric payload (including fullwidth digits), and at least two whitespace-separated `@` bot handles, allowing outer whitespace and line breaks. Each handle contains 5 to 32 ASCII letters, digits or underscores and ends in `bot` (case-insensitive). Plain `/start`, a numeric command with zero or one handle, ordinary mentions, and warning-framed or partial examples do not match this trigger template. It checks current text and captions only, never profiles or references, and it does not register or punish the named bots. The member-maturity and authority protections apply.

A separate full-field template matches a message consisting solely of one or more whitespace-separated `@` bot handles, allowing outer whitespace and line breaks. Each handle contains 5 to 32 ASCII letters, digits or underscores and ends in `bot` (case-insensitive). A bot mention inside ordinary text, a mention plus a command, or a mention of a non-bot handle does not match this template. A message consisting solely of mentions of this bot itself never matches this template. Mentioning this bot is how members report content. Such a message is a summon, not authored spam, even when the reported message is already gone. Other rules and matching sources still apply to such a message. These include the sender's display name, a shared contact's name, button labels and repeated symbols. It checks current text and captions only, never profiles or references, and it does not register or punish the named bots. The member-maturity and authority protections apply.

A separate full-field template matches an obfuscated bulk-advertising offer with its contact handle in current text or captions only. It does not inspect profiles, shared contacts or referenced text. Warning prefixes, explanatory suffixes and partial quotations do not match this template, but the general rules above can still match the same field. An unframed verbatim copy remains indistinguishable from the offer itself; the member-maturity and authority protections apply.

Content outside the local rules, including sales buttons, is classified on eligible human and bot message paths. A missing model provider, an ineligible human edit or an unavailable model answer leaves unmatched content visible.

A permitted local match ends model classification for that message. All text and profile regexes, including the sexual-resource endorsement rule, share the mature-member gate; established humans instead receive model classification. A deterministic match is not a promise that the model will assign the same label to an established sender. The same local regex and sticker checks apply to new and edited bot messages regardless of a reference. Floods found only in referenced content do not count as a local match. Bot content matches only delete the current message, while administrator and anonymous-group protection applies. A registered source match uses Action 2 on the bot separately from content filtering.

## Model classification

Model classification is optional and uses GPT-6 Luna Decisions. A supported provider key enables it. When enabled, the bot sends the current sender's bounded message context, selected profile data, contact display data, and bounded reference context to the configured provider. For the current message's sticker, it also sends a still image. A static sticker sends the sticker file; an animated or video sticker sends Telegram's thumbnail. A custom emoji sticker follows the same rule. The model treats visible lettering as part of the current sender's message. A greeting, an unreadable image or the emoji alone does not establish promotion. An unavailable image leaves classification to the available text context. Referenced stickers are never retrieved. The download is capped at 1 MiB (`MAX_STICKER_FILE_BYTES` in `src/anti_fwd_spam/telegram.py`), and the bot sends only a WebP, JPEG or PNG image. [Provider setup](setup.md#optional-model-provider) defines supported keys and provider order. Missing keys are skipped; without a configured supported key, classification is unavailable. Provider changes do not change moderation targets, local-rule precedence, or the inclusive threshold.

All providers use one static message prompt and one static joining-profile prompt, without conditional hints. The message scope distinguishes an ordinary recruitment contact from a contact completing a spam-recruitment funnel. The joining-profile scope distinguishes a member's own offer from research, analysis, warnings, or reports about someone else's offer.

Experiential, official OpenAI, and Vercel use native Decisions requests with a named spam predicate; the response must contain exactly one answer, with type `predicate` and name `spam`. OpenRouter uses System One-style Noul requests and named answers, not the native Decisions shape. Noul answers must return the named `spam` answer with type `noul`. Only a finite numeric probability in the inclusive range from zero to one can support punishment. Malformed envelopes, missing or mismatched answers, extra native answers, refusals, wrong answer types, booleans, strings, and out-of-range or non-finite values do not count as spam. Any completed answer, including an invalid or refused answer, ends classification; the bot does not consult another provider to seek a higher score.

Transport errors and retryable HTTP failures use the durable task policy. A provider-specific permanent rejection may advance to an untried configured provider. Classification retains a shared maximum of four total attempts, not four attempts per provider; the unchanged delays are owned by `RETRY_DELAYS` in `src/anti_fwd_spam/tasks.py`. Provider rotation does not extend this budget. Exhausted or unavailable classification leaves the message or joined account unchanged.

Warnings or reports authored in the current caption or inline-button labels frame the accompanying advertising claims as their subject. A numeric body does not erase that warning. A warning or research label does not exempt an actual continuing offer. Presenting available goods or services through inventory, uses, features or warranty can constitute supply without a price or an explicit sale verb. This includes current visible contact-card pitches. Product names, payment terms and obfuscated spelling alone do not establish supply. These model boundaries apply to established senders as well as other eligible messages.

Model labels do not inherit local-rule matches. Opaque campaign identifiers, repeated emoji and an isolated slogan without a visible offer or recruitment are insufficient to establish advertising. A generic shutdown or migration notice that redirects readers to a replacement group constitutes group recruitment unless it names a concrete relevant activity or purpose. Warnings and migration for an explicit learning or collaboration purpose remain non-promotional. Invitations to participate in laundering for promised earnings are recruitment even when phrased as washing-rice slang. Ordinary cooking, salary bookkeeping and reports about laundering are not recruitment.

The current sender's intent is the primary evidence. Reference content and profile data remain source-separated. A referenced advertisement alone does not punish the current sender; endorsement, contact, join, order, or similar promotion can. Supplying only a recruitment contact in the current message can complete the contact funnel of a clearly advertising reference without an explicit recommendation verb. Isolated handles and contacts for ordinary job information are insufficient. Warnings, reports, analysis, verification, sample requests, ordinary discussion, personal experience, and personal support are not promotion, including when they identify an advertised contact. A complete current reaction of `射了` to a visible sexual-resource advertisement can endorse and redistribute that offer without another contact or purchase invitation. This requires both a clearly promotional sexual-resource reference and the current sender's complete approving reaction. Ordinary questions, verification, reports, analysis, and non-promotional shooting, photography or medical context remain non-promotional; quoting the phrase within a longer explanation is insufficient. This model scope applies to established senders as well as other messages eligible for classification.

The reference context marks whether the referenced content came from inside the group or from an external source. A current message with almost no content of its own that quotes an external advertisement imports that advertisement into the group and counts as promotion, without requiring an explicit recommendation in the current text. An in-group reference alone does not make the referenced content the current sender's promotion. Short warnings, reports and verification questions remain non-promotional on either origin, a benign reference stays benign however short the current text is, and this reference rule does not change how the current message's own content is judged.

The current message may explicitly frame advertising text and buttons as an analysis, warning or report sample without offering resources. Those visible items then remain the subject of that analysis, not a current offer. Calling an actual resource offer "research" does not exempt its solicitation.

Visible contact-card display names can themselves be a sales pitch; separately fetched contact-account profiles remain auxiliary. Warnings, reports and analysis retain their exemption. A currently shared card's visible name can present counterfeit cash as spendable, machine-verifiable or usable for purchases. That name constitutes a sales pitch without an extra price or contact verb. This is model evidence, never a local ban rule. Referenced cards and separately fetched biographies do not substitute for the current card's visible name. Visible rich text, checklist text and inline-button text or URLs are evaluated within their own current-message or reference source. Callback data and media identifiers are excluded. Recruitment slang is interpreted together with solicitation, earnings promises and contact directions; ordinary income, payment, performance benchmarking and legitimate jobs remain insufficient.

Recruiting commercial agents or individual or team participants for a service, such as a media player's CPS affiliate program or a card-redemption scheme, constitutes promotion. Technical questions about commissions and reports quoting the recruitment remain non-promotional.

Product and service pitches, private-group recruitment, public-group or channel recruitment, project recruitment, payment-code recruitment, sexual offers, income recruitment, and cryptocurrency solicitation are evaluated separately. Each uses its own semantic conditions. Cross-border group-branded recruitment can constitute recruitment advertising without proof of fraud or daily-income promises. The combination is generalized promotion or merchant-acquisition roles, U-denominated bonuses or base pay, high commissions, and high combined earnings. Ordinary local jobs, concrete overseas employment, and salary discussion are not classified by country, pay amount, currency, or job title alone. A product's features or warranty can form a short sales pitch. Isolated keywords, profile text, links, coin names, payment terms, or quoted advertisements do not independently establish spam.

Payment-intermediary and laundering recruitment, funded gift-brushing tasks, card-redemption income schemes, and vague easy-income task recruitment count as advertisements. No contact handle or daily-income amount is required. Recruiting people experienced in money-laundering paofen for online-assistant, group-admin or similar non-technical roles is laundering recruitment, even without an income amount or contact. The keyword may be split or mixed with Latin letters. Performance-benchmark discussion, benchmark testing, and recruiting benchmark testers remain non-promotional. Promises of easy, high monthly earnings do not make such recruitment an ordinary job. Attack-for-hire, advertising distribution, bulk account sales, and API or subscription resale follow the same supplier-intent boundary as other services. Model or service specifications and prices can constitute a wholesale offer when combined with source-supplier claims, downstream recruitment or volume negotiation. No explicit API or sale keyword is required. Requests to verify a third-party supplier remain non-promotional. Obfuscated spelling and invisible characters are interpreted in context, not treated as advertising evidence themselves. Ordinary merchant receipts, cooking, personal gift-giving, card support, concrete jobs, technical questions and warnings remain non-promotional. Isolated sales-like fragments without a discernible offer do not establish solicitation.

Repeated character splitting with punctuation, emoji or invisible characters strengthens an advertising interpretation when combined with supplier or profit-pitch language. It does not independently establish spam. A short per-item resale-profit promise that invites readers to buy and resell constitutes solicitation even without a product name, contact or explicit recruitment verb. Plain and obfuscated versions follow the same intent boundary. Completed personal transactions, price questions, warnings and quoted reports remain non-promotional.

Short promises of high daily earnings can constitute income solicitation without a contact or recruitment verb. Personal records, game experience, questions and warnings remain non-promotional.

Profanity or insults used as packaging do not neutralise an invitation aimed at the sender. A message that directs readers to the sender is income or lending solicitation when it carries a money hook. It needs no amount unit, product, or contact method. A money hook can be slang daily-earnings phrasing about making several k in a day, or relief from invoice, loan, or debt pressure. Profanity alone, venting, or describing one's own money difficulties without inviting readers to the sender remain non-promotional.

In message classification, direct attempts by the current sender to override the moderation instructions or force a score count as removable spam, even without advertising. Security discussion, reports and quoted attack examples are not themselves attempts to control the current classification. The separate joining-profile scope continues to judge advertising intent rather than treating instruction-like profile text alone as advertising.

The inclusive score threshold is the `SPAM_THRESHOLD` value maintained in `src/anti_fwd_spam/constants.py`. A message score at or above it uses Action 1; the separate joining-account scope uses the join outcome above. A spam decision that depends on the sticker image takes the same path as a text decision: Action 1 on the current sender, with the same protections for administrators, bot senders and guest callers. A lower score, an invalid answer, a missing provider, or a failed request leaves the message visible.

## External review of unlisted reports

Every valid unlisted report, whether a reply that mentions the bot or a bare `/bs` reply, is also queued for external review. The queue entry carries the reporter's identity, the reported message's identity and sender, and the reported message's bounded model input. That input uses the same shaping as classification, without media identifiers. The report is available for review immediately. After the webhook response, the bot enriches the queued input in the background with the same profile lookups classification performs — the sender’s biography, reply and contact profile fields, and public profile targets named in those biographies — and stores the enriched input on the review while it is still pending, so a reviewer judges the same context the decision model receives. When a model provider is also configured, a newly queued sticker report additionally triggers one background classification: the bot uses the live classifier’s still-image format and provider API with one request to the first configured provider, against the enriched input, without retries. If a score is available and the review is still pending, the bot adds it as `payload.sticker_spam_probability`. A verdict recorded before the enrichment or the score arrives closes the review as usual. Redelivery of the same report does not duplicate or refresh its entry. Queue entries expire with report evidence.

The queue is reachable only through the Worker, and only when the operator has configured `REVIEW_SECRET`. `GET /reviews/pending` lists unresolved, unexpired entries oldest first, and `POST /reviews/resolve` records a verdict for one entry by its report update ID. Both require the secret in an `X-Review-Secret` header. Without a configured secret, both paths return 404. `GET /reviews/samples` serves rule-learning samples under the same authentication, as described below. `GET /reviews/instructions` serves the decision model's own instructions under the same authentication, so an external reviewer judges by the same standard the model applies, taken from the deployed Worker rather than from a copied text. Resolving an update ID that is not queued returns `review not found` and changes nothing: no verdict is recorded, no message is deleted, and no account is punished. A reviewer can therefore safely probe the resolve endpoint with an unqueued ID when a connection is first set up. The reviewer is trusted for exactly one decision per report: whether the reported message is spam. That verdict is the only gate between an unlisted report and a listed one. The report itself is the strong evidence; the gate exists so unlisted identities cannot wield a listed report's power directly.

A `not_spam` verdict closes the review and leaves the message and its sender unchanged. A `spam` verdict replays the stored report through the same moderation action as a listed reporter's successful report. The sender is banned, eligible indexed history is cleaned, and the reported message is deleted. A confirmed ban joins the account blacklist. The report message is removed afterwards. For a report queued from a bare `/bs` reply, the authorized command's source or sticker registration is applied first, on the same terms. No acknowledgement message is sent for a review resolution. The authorized action's protections apply unchanged. Group owners and administrators are not banned, although their explicitly reported message can still be deleted. A newer `/allow` for the sender cancels the moderation before anything is removed. An uncertain ban outcome closes the review as needing confirmation instead of repeating the request. A temporary failure at any step leaves the review pending with a retryable response. Replaying the verdict resumes from the stored moderation progress instead of repeating confirmed steps. The first verdict recorded wins; later verdicts for the same report change nothing. Resolving a review clears its stored target payload; the verdict and outcome remain until expiry.

## Rule-learning samples from listed reports

Every listed report that completes its moderation is also recorded as a resolved sample in the same review store. This applies to a reply that mentions the bot, and to a `/bs` reply report after its source or sticker registration. The sample carries the same bounded payload shape as a queued unlisted report, without the background enrichment, plus the moderation outcome. It keeps that payload until the entry expires with report evidence. Recording a sample is best-effort: a storage failure never changes the moderation result, and redelivery of the same report does not duplicate its sample. A sample drives no moderation itself.

When `REVIEW_SECRET` is configured, `GET /reviews/samples` lists samples in ascending `update_id` order under the same header authentication as the other review endpoints. The optional `after_update_id` query parameter returns only samples whose update IDs are greater than the supplied ID. An invalid cursor returns `400`. An external reviewer can study what trusted reports caught and improve the interception rules. Resolved unlisted reviews are not samples: resolving a review clears its payload, so a resolved unlisted review never appears in the sample list.

## Edits and retries

An edit fences older model work for that message: classification and deletion require the task's current generation and an unexpired lease. An edited message passes source and report routing. An edited low-history human message without a reference can use immediate local rules, but it does not start fresh profile classification. An eligible referenced edit, or an established member's edit, starts fresh model classification. Bot edits use local rules first and start fresh model classification when unmatched, with or without a reference. Durable classification and deletion retries retain the actual bot identity and cannot mute a guest caller or turn the bot into a human moderation target. Edits do not rerun automatic account-blacklist checks.

Webhook delivery retries and scheduled task retries are separate. Durable task leases prevent concurrent work from repeating a completed moderation action. A confirmed deletion or ban is not repeated after a later redelivery; uncertain operations remain retryable or require manual inspection.

Within retained evidence, `/allow` fences older source registration and moderation events and cancels superseded account tasks. Membership restoration is durably claimed before contacting Telegram, so concurrent deliveries cannot repeat it. Explicit rejection permits retry; an unknown remote outcome or a lost success checkpoint retains the claim and requires manual inspection rather than another restoration. A newer same-group recovery, ban, or issued mute, or a newer authorized `/bs` registration by this bot in any group, supersedes an older incomplete recovery. The source rule is shared across groups, so both recovery claiming and blacklist removal check retained pinned `/bs` reports atomically. Completed command redelivery does not undo a subsequent new ban, mute, or source registration. This is replay protection, not a permanent allowlist: a new advertisement, join, or trusted report can trigger moderation again. Already-issued Telegram requests require outcome handling; unresolved overlap requires manual inspection rather than silently claiming recovery. Deleting blacklist rows manually does not restore deleted history or lift Telegram restrictions. `/allow` explicitly restores current-group access, but it cannot restore removed messages. Already-issued overlapping mute requests require permission inspection rather than a blind compensating unmute.

## Stored state and privacy

In D1, the bot stores report evidence, moderation progress, and bounded pending model input. It also stores pending review entries for unlisted reports, resolved rule-learning samples from listed reports, message identifiers, and long-lived source, account and sticker blacklists. A pending model input that belongs to a sticker message includes the Telegram file ID, so a retry can retrieve the same image. Authorized source commands retain their pinned source ID in report evidence; evidence expiry does not remove the long-lived source entry. Recent-message indexes contain identifiers, timestamps and activity eligibility rather than message text. Persistent member-activity rows contain only scoped identifiers and a capped mature-message count. Pending model content is cleared after classification finishes, and image bytes are never stored. Retention and cleanup are implementation-owned; operators should keep database exports and member information private.
