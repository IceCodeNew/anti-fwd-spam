# anti-fwd-spam

English | [简体中文](README_zh-Hans.md)

A Telegram moderation bot for Cloudflare Workers and D1: handles reports, blocks registered source bots and mention handles, tracks account/sticker blacklists, and optionally classifies ambiguous content (including visible lettering on stickers) with GPT-6 Luna Decisions.

## Is it for you?

Use this bot if you want Telegram group moderation on Cloudflare Workers + D1, can grant the bot administrator delete/restrict permissions, and accept third-party provider terms when enabling optional model classification.

Full features (including permanent mutes) require a **supergroup**. Admins and owners are protected from automatic mutes and bans; confirmed deletions/bans are irreversible in Telegram.

## What the bot does

| Situation | Result |
| --- | --- |
| Listed reporter replies to spam mentioning the bot | Ban reported sender, clean eligible history, delete target. |
| Unlisted member submits a valid reply report | Save evidence and queue for external review; a reviewer's `spam` verdict runs the same ban and cleanup. |
| Message from a registered source bot | Delete message; moderate the source account separately. |
| Low-history message or bot message matches local rules / sticker list | Delete message; mute human senders in supergroups (bots: delete only). |
| Model classifies message as spam | Delete message; mute human senders in supergroups (bots: delete only). Referenced authors and guest callers are untouched. |
| Joining account advertises in nickname or bio | Permanently ban joiner and delete join notice before they speak. |
| Edit or transient network failure | Fence stale work and retry only incomplete steps. |

See [the behavior contract](docs/behavior.md) for full rules.

## Quick start

1. Create a Telegram bot and add it as a test supergroup admin (delete messages + restrict members).
2. Install Git and `mise`, and prepare Cloudflare Workers + D1.
3. Follow [Deployment setup](docs/setup.md) to create D1, apply migrations, set secrets, deploy, and register `/webhook`.

## Everyday use

- **Report spam:** reply to a message mentioning the bot from `REPORTER_IDS`.
- **Ban a joiner:** reply `/ban` to a single-member supergroup join notice (`REPORTER_IDS` adds cross-group blacklist; unlisted admins ban locally only).
- **Submit a DM sample:** with `REVIEW_SECRET` set, a listed reporter forwards spam to the bot in private chat to queue a non-moderating `dm_sample`.
- **Review unlisted reports:** with `REVIEW_SECRET` set, an external reviewer (human or AI agent) polls `/reviews/pending` and `/reviews/samples` over HTTPS and submits verdicts without holding the bot token ([Operations](docs/operations.md#external-review-of-unlisted-reports)).
- **Register sources, stickers, and handles:** send `/bs @source_bot` (registers source + global mention-handle), bare `/bs` reply (registers and reports direct/inline bot source), or `/bs https://t.me/addstickers/<set_name>`. Deleted campaign signatures also record per-chat bot handles automatically.
- **Undo ban/mute:** send `/allow @username` or `/allow <account ID>` in the affected supergroup (`REPORTER_IDS` also clears account/source blacklists; unlisted admins restore local access only).

Low-history members (<10 naturally aged observations) face stricter local regex and mention-handle checks before model classification; established members use model classification only (threshold 0.95 vs 0.90; see [Member maturity](docs/behavior.md#member-maturity)).

## Optional model classification

Set any supported Luna key ([provider setup](docs/setup.md#optional-model-provider)) to classify eligible human and bot messages using bounded text, selected profiles, and current-sticker still images. Warnings, reports, analysis, invalid answers, and refusals never trigger punishment. See [Model classification](docs/behavior.md#model-classification).

## Documentation map

- [Deployment setup](docs/setup.md) — bot, D1, secrets, webhook, deploy.
- [Operations](docs/operations.md) — reports, external review, false-positive recovery, SQL, troubleshooting, privacy.
- [Behavior contract](docs/behavior.md) — authoritative routing, authorization, local/model rules, retries, storage.
- [Live model checks](docs/decision-checks.md) — live fixture testing procedure.
- [Contributing](CONTRIBUTING.md) — local gates, module boundaries, contract sync rules.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before changing behavior; keep contract, tests, and README synchronized.
