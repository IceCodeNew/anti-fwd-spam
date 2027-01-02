---
name: deslopify
description: Run a read-only simplification survey of anti-fwd-spam Worker modules, moderation rules, prompts, docs, and tests, or implement findings a maintainer selected from a previous round. Use whenever the user asks to simplify, deslopify, trim accidental complexity, remove dead code or redundant helpers, audit tests or docs for bloat or drift against docs/behavior.md, look for another round of cleanups, or implement selected items from an earlier simplification survey—even when they do not name this skill.
---

# Deslopify

## Survey

Default to a read-only survey for simplification requests (including "look for another round") without modifying the working tree or creating report files. Keeping the first pass read-only lets the maintainer rank trade-offs before any broad refactor lands. Inspect the latest upstream `master` commit (fetching when remote access is available) or the caller-specified target, such as a module, moderation flow, or pull request diff from merge base to head. When the target differs from the current checkout, read it via git without switching branches and record the exact inspected short SHA. For an open-ended survey, anchor the pass to one cohesive module or flow alongside its callers, `docs/behavior.md` rules, and tests, and look beyond the previous round's modules when evidence points elsewhere. Check recent merges, open PRs, open issues, and any review decisions the user supplied so you do not revive tracked or intentionally deferred proposals.

Step back from incremental commit history and read the target slice as a whole against `AGENTS.md`, `CONTRIBUTING.md`, and `docs/behavior.md`. Patchwork guards, duplicated state transitions, stale contract wording, and defensive wrappers often look normal per commit and only stand out at module scale. Aim for a cleaner mental model, direct control flow, and less accidental complexity, matching what "simpler" means to each file's role:

- **Worker modules** (`src/entry.py`, `src/anti_fwd_spam/`): tight authorization, provenance, fencing, and retry invariants with minimal D1 round trips and cold-start cost.
- **Static rule and prompt modules** (`src/anti_fwd_spam/constants.py`, `src/anti_fwd_spam/rules.py`): import-free boundaries, non-overlapping patterns, and concise final-state prompt rules.
- **Documentation** (`docs/`, `README.md`, `README_zh-Hans.md`): one canonical home per topic in final-state language.
- **Tests and fakes** (`tests/test_*.py`, `tests/*.test.mjs`, `tests/telegram.contract.mjs`, `tests/worker-runtime.mjs`, `tests/telegram-fake.mjs`): self-evident boundary oracles and minimal fakes a reader can trust at a glance.

Both targeted cleanups and deeper representation or boundary redesigns are in scope when they remove real friction or reveal a stronger invariant. Unify code around shared domain invariants rather than superficial likeness. Before proposing to remove or inline a branch, wrapper, or helper, ask what concrete contract breaks without it, and trace each candidate through real callers and observable tests. Skip cosmetic churn already enforced by `ruff` and `ty`.

### Starting lenses

Use these project-specific lenses as a starting point, not an exhaustive checklist:

- **Routing, authorization, and provenance**: Trace `src/entry.py`, `moderation.py`, `policy.py`, `reporting.py`, and `sources.py` against `docs/behavior.md`. Verify that `sender_chat` identities never inherit authorization from compatibility `from` and forwarded messages never run as commands. Confirm that self-exclusion and admin or owner protections hold on every path, and that referenced content, guest callers, or profile text never count as current-sender local evidence. Enforce `CONTRIBUTING.md` module boundaries: keep `constants.py` and `rules.py` free of application imports, update all callers when moving symbols, and avoid compatibility aliases.
- **D1 state, fences, retries, and latency**: Inspect `evidence.py`, `tasks.py`, `actions.py`, and `migrations/` for redundant D1 round trips, duplicated fence queries (`newer_allow_query`, edit generations, task leases), or split state machines across webhook delivery, scheduled retries, `/allow` recovery, and `/reviews/resolve` replays. Check commit and PR history before simplifying guardrails—such as atomic maturity crediting, pinned `/bs` evidence, and uncertain-ban claims—because race and replay protections often look like boilerplate out of context.
- **Local rules, prompts, and model wire handling**: Review `rules.py`, `policy.py`, and `model.py` for overlapping regexes, fragile character classes, duplicated envelope handling across native Decisions and OpenRouter Noul, or drift among `INSTRUCTIONS`, `JOIN_PROFILE_INSTRUCTIONS`, `SPAM_PATTERNS`, and `docs/behavior.md`. Preserve strict finite `[0, 1]` scoring, no score shopping across providers, and failure logging that never leaks credentials or response text.
- **External reviews and DM samples**: Trace `/reviews/pending`, `/reviews/resolve`, `/reviews/samples`, `/reviews/instructions`, `/reviews/stickers`, background enrichment, and `dm_sample` coverage checks across `src/entry.py`, `moderation.py`, `tasks.py`, `telegram.py`, and `evidence.py`. Watch for duplicated threshold or replay logic, untrusted `unlisted` input reaching moderation or rule storage, private `file_id` leaks, redirect-following downloads, and payload-cleanup or retention drift.
- **Tests, fakes, and documentation drift**: Inspect `tests/test_*.py`, `tests/*.test.mjs`, `tests/telegram-fake.mjs`, `tests/worker-runtime.mjs`, and `docs/`. Flag white-box assertions on private helpers or internal SQL state where observable moderation, HTTP, or Telegram outcomes belong. Flag redundant unit tests already covered at the Worker boundary (or vice versa), stale assertions after contract updates, and duplicated rules or migration history in `docs/` and both READMEs.

### Report format

Present the survey directly in the conversation using this structure:

```markdown
## Survey metadata
- Inspected commit: `<short-sha>`
- Scope: <modules, flows, or diff range>
- Focus / constraints: <round-specific constraints, or "none">

## Straightforward internal simplifications and test/doc cleanups
1. **<Title>**
   - Location & call sites: `<path>:<lines>` (`<symbol>`), callers, and relevant PR/commit if any
   - Role fit: why this helps given the file's role (invariants and D1/Worker cost in `src/`, single-source clarity in `docs/`, or oracle clarity in `tests/`)
   - Proposed change: concrete simplification
   - Impact: any effect on `docs/behavior.md`, D1 migrations, model prompts, or operations
   - Verification oracle: observable guarantee or test that distinguishes a correct change

## Broader design, contract, or D1-schema proposals
(Same per-item fields as above, ranked by impact)

## Suspected correctness bugs
(List separately from simplifications; label each item as verified or unmeasured)
```

An empty or short list is a valid result when the inspected slice is already tight. End the survey after reporting it and wait for the maintainer to choose items.

## Implement selected findings

When the maintainer selects items for a PR, carry those items and their review constraints forward. Use one coherent, reviewable commit per item in one PR by default, keeping iterative trial-and-error out of commit history, and follow the maintainer's direction when an item belongs in a separate PR.

Follow `AGENTS.md` and `CONTRIBUTING.md` during implementation:

1. Run the local verification gate: `npm test`, `npm run build -- --outdir .wrangler/test-build`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run --with ty ty check`.
2. Keep `docs/behavior.md` in final-state language without provider scores or dated notes, and sync `README.md`, `README_zh-Hans.md`, and affected `docs/` pages when user-facing behavior changes.
3. Confirm any suspected bug with a focused regression test before presenting it as a fix; otherwise add tests only when an untested observable regression could slip through, and remove redundant or white-box tests selected in the round.

Match extra verification to the claim:

- **Telegram Bot API or fake changes**: Run `npm run test:contract` when Telegram transport handling or `tests/telegram-fake.mjs` changes.
- **Prompt, shaping, parsing, or threshold changes**: Run the live checks in `docs/decision-checks.md` (`DECISION_LIVE_TEST=1`, plus `STICKER_DECISION_LIVE_TEST=1` for sticker changes) on the same active fixtures and provider. Skipped live tests and Worker fake scores do not validate semantic accuracy or provider wire compatibility.
- **D1 round-trip, cold-start, or bundle-size claims**: Measure immediately before and after the relevant commit using the same build and runtime setup.
- **Storage changes**: Keep `migrations/` forward-compatible with existing production rows.

Clean up untracked build artifacts (such as `.wrangler/test-build`) before finishing. Record performance or live-model measurements and their limits in the PR rather than in `docs/`, and return the PR, commit list, and validation results (including any skipped checks) for review.
