# Contributing and maintenance

This project is a Cloudflare Python Worker. Keep behavior changes small, explicit, and covered at the boundary where users observe them.

## Development setup

```bash
mise trust
mise install
mise exec -- uv sync --locked
mise exec -- npm ci --ignore-scripts
```

Run the full local gate:

```bash
npm test
npm run build -- --outdir .wrangler/test-build
uv run ruff check .
uv run ruff format --check .
uv run --with ty ty check
```

The live model suite is intentionally separate because it sends fixture data to a provider and can incur charges. Follow [live model checks](docs/decision-checks.md) when you have an approved provider setup.

## Source boundaries

- `src/anti_fwd_spam/constants.py` owns static model, input-field, provider, profile-limit, and threshold values, including the ordered Luna `MODEL_PROVIDERS` mapping.
- `src/anti_fwd_spam/rules.py` owns static regexes, the shared `INSTRUCTIONS` message prompt, and the `JOIN_PROFILE_INSTRUCTIONS` joining-profile prompt. All providers use these prompts without conditional hints.
- `src/anti_fwd_spam/policy.py` owns Telegram update validation, provenance, configuration parsing, and the local matcher functions used by routing and deferred profile checks.
- `src/anti_fwd_spam/model.py` owns the three-field `ModelConfig` (`url`, `model`, `api_key`), native Decisions and OpenRouter Noul requests and response parsing, model input shaping, profile lookup, and sticker image preparation.
- `src/anti_fwd_spam/telegram.py` owns the Bot API transport, including bounded response reads and file downloads.
- `src/anti_fwd_spam/evidence.py` owns D1 storage: report evidence, moderation progress, model tasks, reviews, and blacklists.
- `src/anti_fwd_spam/sources.py` owns command argument parsing, sticker-link parsing, and account resolution.
- `src/anti_fwd_spam/reporting.py` owns reporting authorization and dispatch of command and reply-report handlers.
- `src/anti_fwd_spam/moderation.py` owns routing and action selection.
- `src/anti_fwd_spam/tasks.py` owns durable classification, profile enrichment, and deletion retries.
- `src/anti_fwd_spam/actions.py` owns Telegram moderation outcomes.
- `src/entry.py` owns the Worker HTTP entrypoint, the review endpoints, and the scheduled trigger.

The constants and rules modules must remain dependency-light. When you move a symbol, update its production and test callers in the same change. Keep the `policy.py` matcher functions as the behavior API used by routing and deferred profile checks. Do not add compatibility aliases merely to hide an unclear ownership boundary.

## Behavior changes

[AGENTS.md](AGENTS.md) defines the behavior-contract rule. When a change affects authorization, routing order, moderation targets, blacklist effects, retry behavior, or model classification boundaries:

1. Update `docs/behavior.md` in final-state language.
2. Add or update behavior tests at the owning boundary.
3. Update README links or usage text when user-facing behavior changes.
4. Run the full local gate and inspect `git diff --check`.

Do not turn a provider score, a Worker fake score, or a dated investigation result into a permanent contract. A contract needs a reproducible fixture and a stated evidence boundary.

## Documentation

The README is the consumer entry point. Deployment commands belong in [docs/setup.md](docs/setup.md), and operating procedures belong in [docs/operations.md](docs/operations.md). Stable behavior belongs in [docs/behavior.md](docs/behavior.md), supported provider configuration in [docs/setup.md](docs/setup.md#optional-model-provider), and the live decision test procedure in [docs/decision-checks.md](docs/decision-checks.md). Keep the English and Chinese README structures aligned, but write idiomatic Chinese rather than translating sentence by sentence.
