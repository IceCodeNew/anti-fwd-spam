# Live model checks

Validate GPT-6 Luna Decisions classification against repository fixtures before accepting prompt or threshold changes.

## Fixture rules

- Store text and joining-profile cases in [`tests/decision-cases.json`](../tests/decision-cases.json) with `spam`, `category`, and `source` fields (`category` is metadata only and is never sent to the model). Keep 1 to 2 representative positives per category plus paired negatives; cover transport layout variants in deterministic unit tests.
- Sanitize every fixture with synthetic handles (`@<contact>`) and `https://example.invalid/`. Never commit real member IDs, phone numbers, raw report JSON, or credentials.
- Keep semantic cases active even when a local regex matches, because established members still reach the model.
- Store sticker image fixtures as base64 still images in [`tests/sticker-images.json`](../tests/sticker-images.json).

## Running the check

Live checks call an external provider and can incur charges. Export a provider key from `MODEL_PROVIDERS` ([`src/anti_fwd_spam/constants.py`](../src/anti_fwd_spam/constants.py)) in your shell; never place keys in files or command arguments.

[`tests/test_decision.py`](../tests/test_decision.py) runs the production formatter, static prompts (`INSTRUCTIONS` and `JOIN_PROFILE_INSTRUCTIONS` in [`src/anti_fwd_spam/rules.py`](../src/anti_fwd_spam/rules.py)), response parser, and `SPAM_THRESHOLD` against the first configured key:

```bash
# Text and joining-profile fixtures
DECISION_LIVE_TEST=1 PYTHONPATH=src uv run python -m unittest tests.test_decision -v

# Sticker image fixture ("BUY NOW" >= SPAM_THRESHOLD, "HELLO" < SPAM_THRESHOLD)
STICKER_DECISION_LIVE_TEST=1 PYTHONPATH=src uv run python -m unittest -v \
  tests.test_decision.StickerDecisionAcceptanceTests.test_user_separates_offer_from_greeting
```

## Interpreting results

- Skipped tests and Worker fake scores do not validate semantic accuracy or provider wire compatibility.
- Track transport errors, timeouts, invalid envelopes, refusals, and valid scores separately. Compare baseline and candidate on the same active fixtures and provider, and repeat near-threshold cases before accepting prompt changes.
- Record score matrices in pull requests or external experiment logs rather than in this file.
