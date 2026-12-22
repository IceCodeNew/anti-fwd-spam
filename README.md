# anti-fwd-spam

English · [简体中文](README_zh-Hans.md)

A Telegram group moderation bot for Cloudflare Workers and D1. It handles member reports, blocks registered source bots and mention handles, tracks account and sticker blacklists, and optionally classifies ambiguous text and lettered stickers with GPT-6 Luna Decisions.

## Before you deploy

Make sure these requirements fit your setup:

- **Infrastructure:** Cloudflare Workers and D1 for hosting and storage.
- **Permissions:** A Telegram **supergroup** where the bot is an administrator with permission to delete messages and restrict members. Basic groups support deletion only, not permanent mutes.
- **Irreversible actions:** Confirmed deletions and bans cannot be undone in Telegram. Group owners and administrators are protected from automatic mutes and bans.
- **Optional model provider:** Enabling semantic classification sends bounded message context and sticker images to a third-party Luna provider under that provider's pricing and privacy terms.

## Everyday commands

| Command / action | Who can run it | Effect |
| --- | --- | --- |
| Reply mentioning `@<bot>` | Listed reporter (`REPORTER_IDS`) | Bans the reported sender, cleans eligible indexed history, and deletes the target message. |
| Reply mentioning `@<bot>` | Unlisted member | Saves evidence and queues the report for external review; no immediate punishment. |
| `/bs @source_bot` | Listed reporter | Registers the source globally (if resolvable) and adds the handle to the global mention-handle blacklist. |
| Bare `/bs` reply | Listed reporter | Registers the target's inline or direct bot source (or sticker) and applies a full report. |
| `/bs https://t.me/addstickers/<set>` | Listed reporter | Registers the sticker set in D1. |
| `/ban` reply to a 1-member join notice | Listed reporter or supergroup admin | Immediately bans the joiner and removes the notice. Only listed reporters add the account to the cross-group blacklist. |
| `/allow @username` or `/allow <id>` | Listed reporter or supergroup admin | Restores access in that supergroup. Only listed reporters also remove the account and source blacklist entries. |
| Forward spam to the bot in DM | Listed reporter (with `REVIEW_SECRET`) | Queues a non-moderating `dm_sample` entry for rule learning. |

## Behavior summary

| Trigger | Result |
| --- | --- |
| Registered source bot | Deletes the current message; moderates the source account independently. |
| Local rule, mention handle, or sticker match | Deletes the message and mutes human senders in supergroups (bots: delete only). |
| Model spam verdict (`≥ 0.90`; `≥ 0.95` for established members) | Deletes the message and mutes human senders in supergroups (bots: delete only). Referenced authors and guest callers are untouched. |
| Advertising in a joiner's nickname or bio | Permanently bans the joiner and deletes the join notice before they speak. |
| Message edit or transient network error | Fences stale work and retries only incomplete steps. |

Low-history members (fewer than 10 naturally aged qualifying messages) face local regex and mention-handle checks before model classification; established members go to the model instead. See [the behavior contract](docs/behavior.md) for exact routing, authorization, and retry rules.

## Quick start

Start with a disposable test supergroup before adding the bot to production groups.

1. Create a bot with [@BotFather](https://t.me/BotFather) and add it to a test supergroup as an administrator (delete messages and restrict members).
2. Install Git and [`mise`](https://mise.jdx.dev/getting-started.html), and prepare a Cloudflare account.
3. Follow [Deployment setup](docs/setup.md) to create D1, apply migrations, configure secrets, deploy the Worker, and register `/webhook`.

## Optional features

- **Semantic classification:** Add a supported Luna key (`EXPERIENTIAL_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, or `AI_GATEWAY_API_KEY`) to classify ambiguous messages, joining profiles, and lettered stickers. See [provider setup](docs/setup.md#optional-model-provider).
- **External review queue:** Set `REVIEW_SECRET` to let a human or AI reviewer poll `/reviews/pending` and `/reviews/samples` over HTTPS and submit verdicts without holding the bot token. See [external review](docs/operations.md#external-review-of-unlisted-reports).

## Documentation

| Document | Scope |
| --- | --- |
| [Deployment setup](docs/setup.md) | Bot permissions, D1 database, secrets, model providers, webhook, and deployment. |
| [Operations](docs/operations.md) | External review smoke test, manual review API, false-positive recovery, D1 SQL, and troubleshooting. |
| [Behavior contract](docs/behavior.md) | Authoritative routing, authorization, local/model rules, retries, and stored state. |
| [Live model checks](docs/decision-checks.md) | Fixture rules and live classification test commands. |
| [Review agent prompt](docs/agent-review.md) | Ready-made prompt and trust boundaries for unattended AI review. |

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) for local test gates, module ownership, and contract-sync rules before opening a pull request.
