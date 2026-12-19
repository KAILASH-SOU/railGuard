# 08 — Testing: `pytest`, `hypothesis`, and `moto`

## What It Is in One Sentence
`pytest` checks specific examples, `hypothesis` tries hundreds of random inputs to break your math invariants, and `moto` runs a fake local AWS in memory so you can test real `boto3` calls without touching your credit card or the internet.

## The Problem It Solves
"I clicked around once and it seemed fine" falls apart the moment a weird float, an out-of-order update, or a sneaky typo hits your live stack during judging.

## How Each Tool Works (Simply)
Think of **three kinds of QA inspectors**:
1. **`pytest` (Example Inspector)**: You write known inputs and expected answers—e.g. `assert normal_cdf(0.0) == pytest.approx(0.5)`. Fast, readable, runs in <1 second.
2. **`hypothesis` (Chaos Mathematician)**: Instead of picking 1 delay (`5.0`), you state a **law that must ALWAYS hold**: *"adding more delay must never decrease `P(miss)`."* Hypothesis generates 120 nasty edge cases (negatives, tiny floats, huge staleness) and tries to prove you wrong! If it breaks, it **shrinks** the input to the simplest failing example.
3. **`moto` (Cardboard-Cutout AWS)**: Wrap a test with `@mock_aws`, and every `boto3.client("dynamodb")`, `events`, or `sns` call talks to an in-memory Python simulation of AWS—supporting real `ConditionExpression`, `TransactWriteItems`, EventBridge buses, and SNS `FilterPolicy`!

## Exactly How Fog Mode Uses Them
- **Unit tests** ([`tests/unit/`](../tests/unit/)): exact CDF values, variance addition, hysteresis deadband, debounce, urgency window, stale fallback notice, contradiction widening, alternative selection, tomorrow fallback, `SimulatedFeed` determinism, GTFS-RT parser.
- **Property tests** ([`tests/property/test_invariants.py`](../tests/property/test_invariants.py)):
  - More delay never lowers `P(miss)` (and `0 <= P <= 1`).
  - More staleness never lowers `sd_slack` or `leg1_sd`.
  - Same input always gives identical output.
- **AWS adapter tests** ([`tests/aws/test_aws_adapters.py`](../tests/aws/test_aws_adapters.py)): verifies conditional write rejects older & duplicate updates, `TripWatch` reverse index, TTL fields, atomic idempotency in `Alerts`, EventBridge `PutEvents`, SNS `FilterPolicy`.
- **E2E test** ([`tests/e2e/test_end_to_end.py`](../tests/e2e/test_end_to_end.py)): executes the **entire 4-Lambda chain** (`trip_api` → `feed_ingest` → Stream record → `risk_evaluator` → EventBridge → `alert_dispatcher` *twice* → `GET /trips/{id}/alerts` returns **1** deduplicated alert with alternatives and explanation!).

## Why Chosen Over Two Alternatives
1. **Manual testing against live AWS only**: slow, costs money, hard to reproduce exact race conditions (like duplicate EventBridge delivery).
2. **`unittest.mock.MagicMock` for `boto3`**: mocks lie! A fake `put_item.return_value = {}` won't catch a syntax error in your DynamoDB `ConditionExpression` string. `moto` actually parses and evaluates DynamoDB expressions!

## Limits, Costs, and Failure Modes
- **Cost**: $0 (all open source, local).
- **`moto` is not 100% identical to AWS**: it doesn't enforce real IAM permissions, real email delivery, or actual DynamoDB Stream polling delays—so you still do one live smoke test after `sam deploy`.
- **Hypothesis speed**: huge `max_examples` can slow CI; 80–120 is a crisp balance for hackathon repos.

## 5 Interview Questions & Answers
1. **Q: Why is `hypothesis` better than hand-picking 3 test numbers for probability math?**
   *A:* Hand-picked examples miss boundary floats and unusual combinations; property tests check universal invariants across hundreds of generated cases.
2. **Q: Why use `moto` instead of mocking `table.put_item` with `unittest.mock`?**
   *A:* `moto` actually evaluates `ConditionExpression` and `TransactWriteItems` semantics, catching real DynamoDB bugs that dumb stubs hide.
3. **Q: What does our E2E test prove by calling `handle_dispatch` twice?**
   *A:* That at-least-once delivery from EventBridge/Lambda results in **exactly one** persisted alert and **one** SNS publish.
4. **Q: What can `moto` NOT verify?**
   *A:* IAM policy typos, real SNS email confirmation clicks, cold-start latency, and exact AWS regional quotas.
5. **Q: Why run `ruff` and `mypy --strict` alongside `pytest`?**
   *A:* `pytest` tests behavior; `mypy` catches type mismatches before runtime (it even caught an `int` vs `str` logging type issue and `Trip | None` narrowing in this repo!); `ruff` catches unused vars, import issues, and style bugs.

## Mini-Exercise
Look at [`tests/property/test_invariants.py`](../tests/property/test_invariants.py). Write one more property idea in plain English (e.g., comparing `same_platform` vs `step_free` for the same trip and delay). Should `step_free` ever have *lower* `P(miss)` than `same_platform` when slack is positive?
