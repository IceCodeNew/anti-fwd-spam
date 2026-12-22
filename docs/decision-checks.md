# Live model checks

This runbook defines the repeatable procedure for validating GPT-6 Luna Decisions semantic classification against repository fixtures.

## Fixture rules

- Store text and joining-profile cases in `tests/decision-cases.json` with `spam`, `category`, and `source` fields (`category` is metadata only and is never sent to the model). Keep 1 to 2 representative positives per category plus paired negatives for intent and source boundaries; test equivalent transport layouts in deterministic tests.
- Sanitize every fixture with synthetic usernames, `@<contact>`, and `https://example.invalid/`. Never commit real member IDs, phone numbers, report JSON, or credentials. Mark reconstructed or unavailable fields explicitly.
- Keep semantic cases active even when a local regex matches, because established members still reach the model. Derive expected labels from visible intent rather than low-history regexes.
- Store sticker image fixtures as base64 still images in `tests/sticker-images.json`.

## Running the check

Live checks send fixture data to an external provider and can incur charges. Export an approved Luna credential from `MODEL_PROVIDERS` (`src/anti_fwd_spam/constants.py`) in your local shell environment; never place credentials in files or command arguments.

`tests/test_decision.py` exercises the production formatter, static prompts (`INSTRUCTIONS` and `JOIN_PROFILE_INSTRUCTIONS` in `src/anti_fwd_spam/rules.py`), response parser, timeout, and `SPAM_THRESHOLD` against the first configured provider key:

```bash
# Text and joining-profile suite
DECISION_LIVE_TEST=1 PYTHONPATH=src uv run python -m unittest tests.test_decision -v

# Sticker image check ("BUY NOW" >= SPAM_THRESHOLD, "HELLO" < SPAM_THRESHOLD)
STICKER_DECISION_LIVE_TEST=1 PYTHONPATH=src uv run python -m unittest -v \
  tests.test_decision.StickerDecisionAcceptanceTests.test_user_separates_offer_from_greeting
```

## Interpreting results

- Skipped cases and Worker fake scores do not measure semantic model accuracy or public gateway wire compatibility; verify wire parsing with deterministic tests.
- Track transport errors, timeouts, invalid envelopes, refusals, and valid scores separately. Record the fixture revision, provider and model, active and skipped counts, score range, and any false positives or false negatives.
- When changing prompts, compare baseline and candidate on the same active fixtures and provider, and repeat near-threshold cases before accepting the change.
- Record text and image results separately per provider. Keep historical score matrices in pull requests or external experiment logs rather than in this document.
