# Contributing and maintenance

This repository implements a Cloudflare Python Worker. Keep behavior changes small, explicit, and verified at user-observable boundaries.

## Development setup

1. Install toolchains and dependencies:

   ```bash
   mise trust && mise install
   mise exec -- uv sync --locked
   mise exec -- npm ci --ignore-scripts
   ```

2. Run the full local verification gate before opening a pull request:

   ```bash
   npm test
   npm run build -- --outdir .wrangler/test-build
   uv run ruff check .
   uv run ruff format --check .
   uv run --with ty ty check
   ```

Live model checks are separate because they call external providers; see [docs/decision-checks.md](docs/decision-checks.md).

## Source boundaries

| Module | Ownership |
| --- | --- |
| `src/anti_fwd_spam/constants.py` | Static thresholds, limits, content fields, and `MODEL_PROVIDERS`. |
| `src/anti_fwd_spam/rules.py` | Static regexes, `INSTRUCTIONS`, and `JOIN_PROFILE_INSTRUCTIONS`. |
| `src/anti_fwd_spam/policy.py` | Update validation, provenance, config parsing, and the local matcher API. |
| `src/anti_fwd_spam/model.py` | `ModelConfig`, Decisions and OpenRouter Noul wire formats, input shaping, profile lookup, and sticker images. |
| `src/anti_fwd_spam/telegram.py` | Bot API transport, bounded reads, and file downloads. |
| `src/anti_fwd_spam/evidence.py` | D1 storage for reports, progress, tasks, reviews, and blacklists. |
| `src/anti_fwd_spam/sources.py` | Command and sticker-link parsing and account resolution. |
| `src/anti_fwd_spam/reporting.py` | Reporting authorization and plugin dispatch. |
| `src/anti_fwd_spam/moderation.py` | Routing and action selection. |
| `src/anti_fwd_spam/tasks.py` | Durable classification, enrichment, and deletion retries. |
| `src/anti_fwd_spam/actions.py` | Telegram moderation outcomes. |
| `src/entry.py` | Worker HTTP entrypoint, review endpoints, and scheduled trigger. |

Keep `constants.py` and `rules.py` free of application imports, update all callers when moving symbols, and avoid compatibility aliases.

## Behavior changes

Per [AGENTS.md](AGENTS.md), any change that affects authorization, routing, moderation targets, blacklists, retries, or model boundaries must:

1. Update `docs/behavior.md` in final-state language using reproducible fixtures and evidence boundaries (never provider scores or dated investigation notes).
2. Add or update behavior tests at the owning boundary.
3. Update `README.md` and `README_zh-Hans.md` when user-facing behavior changes.
4. Pass the full local gate and `git diff --check`.

## Documentation

Keep one canonical home per topic: consumer entry point in `README.md` and `README_zh-Hans.md` (matching structure, idiomatic Chinese), deployment in [docs/setup.md](docs/setup.md), runbooks in [docs/operations.md](docs/operations.md), stable contract in [docs/behavior.md](docs/behavior.md), review prompt in [docs/agent-review.md](docs/agent-review.md), and live checks in [docs/decision-checks.md](docs/decision-checks.md).
