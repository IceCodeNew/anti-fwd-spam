# anti-fwd-spam

English | [简体中文](README_zh-Hans.md)

A Telegram moderation bot for Cloudflare Workers and D1. It handles reports, blocks messages from registered source bots, tracks account and sticker blacklists, and can classify ambiguous content with an optional decision model. The model reads the visible lettering on the current message's sticker.

## Is it for you?

Use this bot when you need moderation inside Telegram groups and you are comfortable with:

- Cloudflare Workers and D1 for hosting and storage.
- Telegram administrator permissions for deleting messages and restricting members.
- A separate model provider when you enable model classification.

Use a **supergroup** for the complete feature set. Basic groups can delete messages but cannot provide permanent mutes. Administrators and group owners are protected from automatic mutes and bans. A confirmed ban or deletion can remove history that Telegram cannot restore.

## What the bot does

| Situation | Result |
| --- | --- |
| An authorized reporter replies to a spam message and mentions the bot | Ban the reported sender and clean eligible indexed history. |
| An unlisted member submits a valid reply report | Save evidence and queue it for external review, without automatic punishment. A reviewer's spam verdict applies the same ban and cleanup as a trusted report. |
| A message comes from a registered source bot | Delete the current message; moderate the source account separately. |
| A new message matches a local rule or registered sticker | Delete the current message; mute human senders when supported. Bot senders receive deletion only. |
| The model classifies a message as spam | Delete the current message; mute human senders when supported. Bot senders receive deletion only. Referenced authors and guest callers are not punished. |
| A joining account advertises through its nickname or profile | Permanently ban the matched member and delete the join notice, even before they speak. |
| A message is edited, or a network request fails temporarily | Fence stale work and retry only the pending operation. |

See [the behavior contract](docs/behavior.md) for the complete routing and protection rules.

## Quick start

1. Create a Telegram bot. Add it to a disposable test supergroup as an administrator with permission to delete messages and restrict members.
2. Prepare Cloudflare Workers, D1, Git, and `mise`.
3. Create the D1 database, apply migrations, save the required Worker secrets, deploy the Worker, and register its `/webhook` endpoint.
4. Configure trusted reporting identities before you use `/bs` or automatic reports.

The copy-pasteable setup is in [Deployment setup](docs/setup.md). Start with a test group: reports and bans can have destructive effects.

## Everyday use

- **Report spam:** reply to the target message and mention the moderation bot from a trusted reporting identity.
- **Ban a new member** by replying `/ban` to a supergroup join notice that names one person. The bot bans the member immediately, even before they speak. For anyone in `REPORTER_IDS`, including administrators, the bot also adds the account to its blacklist across groups. Other administrators and owners can ban only in that supergroup.
- **Submit a sample:** with `REVIEW_SECRET` configured, a trusted reporting identity forwards a spam message to the bot in a private chat. The bot acknowledges it and queues it for review; a sample never bans, deletes or registers anything. Edited submissions and forwards from unlisted accounts are ignored, and a forwarded message is never treated as a `/bs` or `/allow` command. See [Operations](docs/operations.md#external-review-of-unlisted-reports).
- **Review unlisted reports:** with `REVIEW_SECRET` configured, an external reviewer fetches queued unlisted reports over HTTPS and records a verdict. You can give the secret to an AI agent service such as Muse, or another automation, to work the queue on a schedule. The same secret also exposes acted listed reports as read-only samples for rule learning. The secret cannot send messages or ban accounts directly, and the bot token never reaches the reviewer. See [Operations](docs/operations.md#external-review-of-unlisted-reports).
- **Register a source:** send `/bs @source_bot` from a trusted identity. Only authorized `/bs` commands add sources to the global blacklist, which also covers direct and guest bot messages.
- **Block and report a bot source:** reply with bare `/bs` to a direct bot message. On an inline message, the same command handles both the sender and the source.
- **Register a sticker set:** send its complete `https://t.me/addstickers/<set_name>` URL with `/bs`.
- **Block a promotion handle:** the same `/bs @channel_name` command also adds the handle to the mention-handle blacklist, even when the account cannot be resolved. When a low-history member mentions that handle in text or a caption, the bot deletes the message and mutes the member. Messages from established members go to the model instead, and messages from trusted reporting identities skip the handle check. When the bot deletes a campaign signature such as `@some_bot campaign_001`, it also records that bot handle for the group, provided Telegram resolves the bot and it is not a member there; later mentions of it in that group are then handled like a `/bs` handle.
- **Undo a ban or mute:** a listed reporter sends `/allow @username` or `/allow <account ID>` in the affected supergroup. This removes the blacklist entries and restores access. An owner or administrator of that supergroup can send the same command to restore access there only, leaving the blacklist entries in place. See [Operations](docs/operations.md) for username lookup limits and other false-positive recovery.

Reporting identity, administrator protection, source attribution, sticker handling, and false-positive recovery are defined by [the behavior contract](docs/behavior.md).

Local text and profile regexes act before model classification until a member has ten qualifying observed messages. Those messages must have naturally aged out of the history index. For established members, regex matches alone do not trigger moderation. The model must score their message at least 0.95 for a spam decision. Other messages use 0.90. This low-history policy is stricter, including replies and quotes: a matched message can be removed even when it is an example or a warning. Reporting and administrator protections remain in place. See [the behavior contract](docs/behavior.md#member-maturity) for counting and retention boundaries.

## Optional model classification

Configure a supported provider key to enable GPT-6 Luna Decisions for eligible human and bot messages. Unmatched bot messages, including edits, receive model classification after local filtering. See [provider setup](docs/setup.md#optional-model-provider) for configuration, privacy and cost boundaries. The bot sends bounded text context and selected profile data. When a sticker reaches model classification, it also sends the current sticker image, or the thumbnail of an animated or video sticker.

The model judges whether the current sender is promoting an offer or recruiting participants. It reads captions, contact cards, buttons, and lettering on the current sticker. Warnings, reports, analysis, and ordinary discussion are not themselves promotion. A spam decision removes the current message and can mute a human sender. For an actual bot sender, it only deletes that message; automatic content matches do not add global blacklist entries or affect other groups. It does not punish referenced authors or guest callers. Local filtering can act before the model under the [member-maturity policy](docs/behavior.md#member-maturity).

Invalid model answers and refusals do not trigger punishment. An unavailable sticker image leaves classification to the text context. A spam verdict based on a sticker image is handled like a text verdict. See [model classification](docs/behavior.md#model-classification) for the complete decision and protection rules.

## Documentation map

- [Deployment setup](docs/setup.md): create the bot, database, secrets, webhook, and deployment.
- [Operations](docs/operations.md): reports, source and sticker lists, false positives, troubleshooting, privacy, and retention.
- [Behavior contract](docs/behavior.md): final routing, authorization, moderation, retry, and storage behavior.
- [Live model checks](docs/decision-checks.md): safe, repeatable live-classification procedure and fixture rules.
- [Contributing and maintenance](CONTRIBUTING.md): development commands, module boundaries, and change requirements.

## Contributing

Read [Contributing and maintenance](CONTRIBUTING.md) before you change behavior. Keep behavior changes, behavior tests, and the contract synchronized. Run the documented checks before you open a pull request.
