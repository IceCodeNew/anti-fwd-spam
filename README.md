# anti-fwd-spam

English · [简体中文](README_zh-Hans.md)

A Telegram supergroup moderation bot built on Cloudflare Workers and D1. It handles member reports, enforces source-bot, account, sticker, and mention-handle blacklists, filters spam with local rules, and optionally classifies ambiguous messages, joining profiles, and lettered stickers with GPT-6 Luna Decisions.

## Usage

| Command or action | Who can run it | Result |
| --- | --- | --- |
| Reply mentioning `@<bot>` | Listed reporter (`REPORTER_IDS`) | Bans the reported sender, cleans eligible history, and deletes the message. |
| Reply mentioning `@<bot>` | Unlisted member | Queues the report for external review; takes no immediate action. |
| `/bs @source_bot` | Listed reporter | Registers the resolvable source globally and blacklists the handle globally. |
| Bare `/bs` reply | Listed reporter | Registers the target's inline/direct bot or sticker and executes a full report. |
| `/bs https://t.me/addstickers/<set>` | Listed reporter | Blacklists the sticker set in D1. |
| `/ban` reply to a 1-member join notice | Listed reporter or supergroup admin | Bans the joiner and removes the notice (only listed reporters add to the global blacklist). |
| `/allow @username` or `/allow <id>` | Listed reporter or supergroup admin | Restores access in that supergroup (only listed reporters also clear D1 blacklists). |
| `/moo` or `/moo moo` … | Any group member (not anonymous admins) | Replies with a cow, like `apt moo`. |
| Forward spam to the bot in DM | Anyone (with `REVIEW_SECRET`) | Explains and deletes if local rules or the model already intercept it; otherwise queues a non-moderating `dm_sample` for external review (unlisted samples are untrusted). |

Automatic filtering deletes matching messages and permanently mutes human senders in supergroups (bots are deleted only); blacklisted accounts and promotional joiners are banned with eligible history cleaned. Established members (≥10 naturally aged messages) bypass low-history regex and mention-handle checks and go to the model instead. See [the behavior contract](docs/behavior.md) for exact routing, authorization, thresholds, and retry semantics.

## Quick start

Test in a disposable supergroup before adding the bot to production groups.

1. Create a bot with [@BotFather](https://t.me/BotFather) and add it to a test supergroup as an administrator (delete messages and restrict members).
2. Install Git and [`mise`](https://mise.jdx.dev/getting-started.html) with a Cloudflare account.
3. Follow [Deployment setup](docs/setup.md) to create D1, apply migrations, configure secrets, deploy the Worker, and register `/webhook`.

### Optional capabilities

- **Semantic classification:** Configure any supported key in `MODEL_PROVIDERS` ([setup](docs/setup.md#optional-model-provider)) to score ambiguous text, joining profiles, and lettered stickers with GPT-6 Luna Decisions.
- **External review API:** Set `REVIEW_SECRET` to let a human or AI reviewer poll pending reports, inspect reported stickers and submit verdicts over HTTPS without holding `BOT_TOKEN` ([operations](docs/operations.md#external-review-of-unlisted-reports)).

## Caveats

- **Platform:** Runs on Cloudflare Workers with a Cloudflare D1 database (`REPORTS`).
- **Permissions:** Requires a Telegram **supergroup** with delete and restrict admin rights; basic groups support message deletion only.
- **Irreversible actions:** Confirmed deletions and bans cannot be undone in Telegram. Group owners and administrators are protected from automatic moderation.
- **Third-party model data:** Enabling a Luna provider sends bounded message context and sticker images under that provider's pricing and privacy terms.

## Documentation

| Document | Scope |
| --- | --- |
| [Deployment setup](docs/setup.md) | Bot setup, D1 migrations, secrets, model providers, webhook, and deployment. |
| [Operations](docs/operations.md) | External review smoke test, review API commands, false-positive recovery, D1 SQL, and troubleshooting. |
| [Behavior contract](docs/behavior.md) | Authoritative routing, authorization, local and model boundaries, retries, and stored state. |
| [Live model checks](docs/decision-checks.md) | Fixture rules and live classification commands. |
| [Review agent prompt](docs/agent-review.md) | Prompt and trust boundaries for unattended AI review. |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for local verification gates, module ownership, and contract-sync rules.
