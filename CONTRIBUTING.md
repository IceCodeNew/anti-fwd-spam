# Contributing

This repository implements a Cloudflare Python Worker. Keep behavior changes small, explicit, and verified at user-observable boundaries.

## Setup and verification gate

1. Install toolchains and dependencies:

   ```bash
   mise trust && mise install
   mise exec -- uv sync --locked
   mise exec -- npm ci --ignore-scripts
   ```

2. Run the full local gate before opening a pull request:

   ```bash
   npm test
   npm run build -- --outdir .wrangler/test-build
   uv run ruff check .
   uv run ruff format --check .
   uv run --with ty ty check
   ```

Live model checks call external providers and run separately; see [docs/decision-checks.md](docs/decision-checks.md).

## Source boundaries

| Module | Ownership |
| --- | --- |
| [`src/anti_fwd_spam/constants.py`](src/anti_fwd_spam/constants.py) | Thresholds, limits, content fields, and `MODEL_PROVIDERS`. |
| [`src/anti_fwd_spam/rules.py`](src/anti_fwd_spam/rules.py) | Static regexes, `INSTRUCTIONS`, and `JOIN_PROFILE_INSTRUCTIONS`. |
| [`src/anti_fwd_spam/policy.py`](src/anti_fwd_spam/policy.py) | Update validation, provenance, config parsing, and local matchers. |
| [`src/anti_fwd_spam/model.py`](src/anti_fwd_spam/model.py) | `ModelConfig`, Decisions and OpenRouter Noul wire formats, input shaping, profile lookup, and sticker images. |
| [`src/anti_fwd_spam/telegram.py`](src/anti_fwd_spam/telegram.py) | Bot API transport, bounded reads, and file downloads. |
| [`src/anti_fwd_spam/evidence.py`](src/anti_fwd_spam/evidence.py) | D1 storage for reports, progress, tasks, reviews, and blacklists. |
| [`src/anti_fwd_spam/sources.py`](src/anti_fwd_spam/sources.py) | Command and sticker-link parsing and account resolution. |
| [`src/anti_fwd_spam/reporting.py`](src/anti_fwd_spam/reporting.py) | Reporting authorization and plugin dispatch. |
| [`src/anti_fwd_spam/moderation.py`](src/anti_fwd_spam/moderation.py) | Routing and action selection. |
| [`src/anti_fwd_spam/moo.py`](src/anti_fwd_spam/moo.py) | `/moo` easter egg cows, lines, and cooldown. |
| [`src/anti_fwd_spam/tasks.py`](src/anti_fwd_spam/tasks.py) | Durable classification, enrichment, and deletion retries. |
| [`src/anti_fwd_spam/actions.py`](src/anti_fwd_spam/actions.py) | Telegram moderation outcomes. |
| [`src/entry.py`](src/entry.py) | Worker HTTP entrypoint, review endpoints, and scheduled trigger. |

Keep `constants.py` and `rules.py` free of application imports, update all callers when moving symbols, and avoid compatibility aliases.

## Behavior and documentation sync

Follow [AGENTS.md](AGENTS.md) for contract changes: update [`docs/behavior.md`](docs/behavior.md) in final-state language (no provider scores or dated notes), add or update boundary tests, sync [`README.md`](README.md) and [`README_zh-Hans.md`](README_zh-Hans.md) when user-facing behavior changes, and keep one canonical home per topic across `docs/`.

## Simplification survey

Before opening a pull request, run the [`deslopify`](.agents/skills/deslopify/SKILL.md) skill as a read-only survey against your diff from merge base to `HEAD`. Use the same skill against upstream `master` for periodic cleanup rounds. Keep surveys read-only, and implement only maintainer-selected findings under the skill's commit, verification, and cleanup rules.
