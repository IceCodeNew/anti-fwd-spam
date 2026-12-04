# anti-fwd-spam

English | [简体中文](README_zh-Hans.md)

A Telegram moderation bot for Cloudflare Workers and D1. It handles reports, blocks messages from registered source bots, tracks account and sticker blacklists, and can classify ambiguous text with an optional decision model.

## Is it for you?

Use this bot when you need moderation inside Telegram groups and are comfortable with:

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
| A message is edited or a network request fails temporarily | Fence stale work and retry only the pending operation. |

See [the behavior contract](docs/behavior.md) for the complete routing and protection rules.

## Quick start

1. Create a Telegram bot and add it to a disposable test supergroup as an administrator with permission to delete messages and restrict members.
2. Prepare Cloudflare Workers, D1, Git, and `mise`.
3. Create the D1 database, apply migrations, save the required Worker secrets, deploy the Worker, and register its `/webhook` endpoint.
4. Configure trusted reporting identities before using `/bs` or automatic reports.

The complete copy-pasteable setup is in [Deployment setup](docs/setup.md). Start with a test group: reports and bans can have destructive effects.

## Everyday use

- **Report spam:** reply to the target message and mention the moderation bot from a trusted reporting identity.
- **Review unlisted reports:** with `REVIEW_SECRET` configured, an external reviewer can fetch queued unlisted reports and resolve them over HTTPS. You can give the secret to an AI agent service such as Muse: the agent polls the queue on a schedule, judges each report, and returns verdicts, so reports that no human watches still get reviewed. The same secret also exposes listed reporters' acted reports as read-only samples, which the agent can study to propose interception-rule improvements. The secret can only read and resolve the queue; the bot token never leaves the Worker. After connecting an agent, run the smoke test in [Operations](docs/operations.md#external-review-of-unlisted-reports) once, interactively, so its first verdict is not stalled behind a platform approval prompt.
- **Register a source:** send `/bs @source_bot` from a trusted identity. Only authorized `/bs` commands add sources to the global blacklist, which also covers direct and guest bot messages.
- **Block and report a bot source:** reply with bare `/bs` to a direct bot message, or to an inline message when both its sender and source should be handled.
- **Register a sticker set:** send its complete `https://t.me/addstickers/<set_name>` URL with `/bs`.
- **Undo a ban or mute:** a listed reporter sends `/allow @username` or `/allow <account ID>` in the affected supergroup to remove its blacklist entries and restore access; an administrator of that supergroup can also send it to restore access there only, leaving the blacklist entries in place. See [Operations](docs/operations.md) for username lookup limits and other false-positive recovery.

Reporting identity, administrator protection, source attribution, sticker handling, and false-positive recovery are defined by [the behavior contract](docs/behavior.md).

Local text/profile regexes apply before model classification until a member has ten qualifying observed messages that have naturally aged out of the history index. Established members use model classification instead of direct regex punishment. This is a stricter low-history policy, including replies and quotes; matched messages may be removed even when they are examples or warnings. Reporting and administrator protections remain in place. See [the behavior contract](docs/behavior.md#member-maturity) for counting and retention boundaries.

## Optional model classification

Configure a supported provider key to enable GPT-6 Luna Decisions for eligible human and bot messages. Unmatched bot messages, including edits, receive model classification after local filtering. See [provider setup](docs/setup.md#optional-model-provider) for configuration, privacy and cost boundaries, and [compatibility and migration](docs/setup.md#compatibility-and-migration) before upgrading a Jev deployment. The bot sends bounded text context and selected profile data, plus the current sticker image when a sticker reaches model classification.

The model judges whether the current sender is promoting an offer or recruiting participants, including through captions, contact cards and buttons. Warnings, reports, analysis and ordinary discussion are not themselves promotion. A spam decision removes the current message and can mute a human sender. For an actual bot sender, it only deletes that message; automatic content matches do not add global blacklist entries or affect other groups. It does not punish referenced authors or guest callers. Local filtering can act before the model under the [member-maturity policy](docs/behavior.md#member-maturity).

Invalid model answers and refusals do not trigger punishment. See [model classification](docs/behavior.md#model-classification) for the complete decision and protection rules.

## Documentation map

- [Deployment setup](docs/setup.md) — create the bot, database, secrets, webhook, and deployment.
- [Operations](docs/operations.md) — reports, source/sticker lists, false positives, troubleshooting, privacy, and retention.
- [Behavior contract](docs/behavior.md) — final routing, authorization, moderation, retry, and storage behavior.
- [Live model checks](docs/decision-checks.md) — safe, repeatable live-classification procedure and fixture rules.
- [Contributing and maintenance](CONTRIBUTING.md) — development commands, module boundaries, and change requirements.

## Contributing

Read [Contributing and maintenance](CONTRIBUTING.md) before changing behavior. Keep behavior changes, behavior tests, and the contract synchronized. Run the documented checks before opening a pull request.
