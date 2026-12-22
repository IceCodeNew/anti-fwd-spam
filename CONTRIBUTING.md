# Contributing and maintenance

Cloudflare Python Worker. Keep behavior changes small, explicit, and tested at user-observable boundaries.

## Development setup

```bash
mise trust && mise install
mise exec -- uv sync --locked
mise exec -- npm ci --ignore-scripts
```

Full local gate:

```bash
npm test
npm run build -- --outdir .wrangler/test-build
uv run ruff check .
uv run ruff format --check .
uv run --with ty ty check
```

Live model checks are separate; see [docs/decision-checks.md](docs/decision-checks.md).

## Source boundaries

| Module | Ownership |
| --- | --- |
| `src/anti_fwd_spam/constants.py` | Static thresholds, limits, content fields, and `MODEL_PROVIDERS`. |
| `src/anti_fwd_spam/rules.py` | Static regexes, `INSTRUCTIONS`, and `JOIN_PROFILE_INSTRUCTIONS` (dependency-light). |
| `src/anti_fwd_spam/policy.py` | Update validation, provenance, config parsing, and local matcher API. |
| `src/anti_fwd_spam/model.py` | `ModelConfig`, Decisions/Noul requests & parsing, input shaping, profile lookup, sticker images. |
| `src/anti_fwd_spam/telegram.py` | Bot API transport, bounded reads, and file downloads. |
| `src/anti_fwd_spam/evidence.py` | D1 storage for reports, progress, tasks, reviews, and blacklists. |
| `src/anti_fwd_spam/sources.py` | Command/sticker-link parsing and account resolution. |
| `src/anti_fwd_spam/reporting.py` | Reporting authorization and plugin dispatch. |
| `src/anti_fwd_spam/moderation.py` | Routing and action selection. |
| `src/anti_fwd_spam/tasks.py` | Durable classification, enrichment, and deletion retries. |
| `src/anti_fwd_spam/actions.py` | Telegram moderation outcomes. |
| `src/entry.py` | Worker HTTP entrypoint, review endpoints, and scheduled trigger. |

Keep `constants.py` and `rules.py` dependency-light, update callers when moving symbols, and avoid compatibility aliases.

## Behavior changes

Per [AGENTS.md](AGENTS.md), any change affecting authorization, routing, moderation targets, blacklists, retries, or model boundaries must:

1. Update `docs/behavior.md` in final-state language (reproducible fixtures and evidence boundaries only—no provider scores or dated notes).
2. Add or update behavior tests at the owning boundary.
3. Update README usage/links when user-facing behavior changes.
4. Pass the full local gate and `git diff --check`.

## Documentation

Keep README as the consumer entry point (EN and ZH-Hans aligned, idiomatic Chinese), deployment in [docs/setup.md](docs/setup.md), operations in [docs/operations.md](docs/operations.md), stable behavior in [docs/behavior.md](docs/behavior.md), and live checks in [docs/decision-checks.md](docs/decision-checks.md).
