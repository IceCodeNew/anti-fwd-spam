# Live model checks

Repeatable procedure for testing GPT-6 Luna Decisions semantic classification against fixtures.

## Fixture rules

- Store semantic cases in `tests/decision-cases.json` with `spam`, `category`, and `source` fields (category is metadata only). Keep 1–2 representative positives per category plus paired negatives for key intent/source boundaries; test equivalent transport layouts in deterministic tests.
- Sanitize all fixtures: synthetic usernames, `@<contact>`, and `https://example.invalid/` only—no real IDs, phones, report JSON, or credentials. Mark reconstructed/unavailable fields explicitly.
- Keep semantic cases active even if a local regex matches (established humans still reach the model). Derive expected labels from visible intent, independent of low-history regexes.
- Store sticker test images as base64 in `tests/sticker-images.json` (run via its own test method).

## Running the check

`tests/test_decision.py` uses the production formatter, prompts, parser, timeout, and threshold against the first configured key in `MODEL_PROVIDERS` (`src/anti_fwd_spam/constants.py`). Export the key locally (never put credentials in files or CLI args; live runs send fixture data and may incur charges):

```bash
# Text and joining-profile suite
DECISION_LIVE_TEST=1 PYTHONPATH=src uv run python -m unittest tests.test_decision -v

# Sticker image recognition ("BUY NOW" >= SPAM_THRESHOLD, "HELLO" < SPAM_THRESHOLD)
STICKER_DECISION_LIVE_TEST=1 PYTHONPATH=src uv run python -m unittest -v \
  tests.test_decision.StickerDecisionAcceptanceTests.test_user_separates_offer_from_greeting
```

## Interpreting results

- Skipped cases and Worker fake scores do not measure semantic model accuracy or public gateway wire compatibility (verify wire parsing with deterministic tests).
- Separate errors, timeouts, invalid envelopes, refusals, and valid scores. Report fixture revision, provider/model, active/skipped counts, score range, and FP/FN cases.
- For prompt changes, compare baseline vs candidate on the same fixtures and provider; repeat near-threshold cases before accepting.
- Record text and image results separately per provider. Keep historical score matrices in PRs or external logs, not here.
