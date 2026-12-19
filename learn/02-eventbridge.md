# 02 — Amazon EventBridge (Rules, Scheduler & Custom Bus)

## What It Is in One Sentence
EventBridge is AWS's smart post office: it routes JSON events (and timed cron ticks) from producers to subscribers based on pattern-matching rules without the two sides knowing each other exist.

## The Problem It Solves
If `risk_evaluator` called `alert_dispatcher` directly with `lambda.invoke()`, then adding a second consumer later (say, a Slack bot or analytics logger) would force you to **edit** `risk_evaluator`—tight coupling! EventBridge decouples them: `risk_evaluator` simply announces *"Hey, `RiskChanged` happened!"* onto a bus, and anyone interested subscribes via a rule.

## How It Works Inside (Simply)
Think of a **newspaper press + sorting room**:
- **Event Bus**: a named pipe where JSON envelopes land (`fogmode-bus`). Every event has `source`, `detail-type`, and `detail` (your payload).
- **Rules**: `if` statements written in JSON (`source == "fogmode.risk" AND detail-type == "RiskChanged"`). When an event matches, EventBridge forwards it to all configured targets (here `AlertDispatcherFunction`).
- **Scheduler / Rate expressions**: a built-in alarm clock (`rate(1 minute)`) that fires a wake-up event every 60 seconds—no Linux `crontab` needed.
- **Retry & Dead-Letter Queue (DLQ)**: if EventBridge cannot reach a target, it retries (`MaximumRetryAttempts: 3`) and then drops the event into `FailureDLQ` so nothing vanishes silently.

## Exactly How Fog Mode Uses It
1. **Two 1-minute schedules** in [`template.yaml`](../template.yaml):
   - `PollEveryMinute` → wakes `feed_ingest`.
   - `StaleSweepEveryMinute` → wakes `risk_evaluator` even when zero feed updates arrive (critical for Fog Mode!).
2. **One custom bus (`FogModeEventBus`)**: isolates our domain events (`fogmode.risk` / `RiskChanged`) from noisy AWS account events on the default bus.
3. **One publisher adapter**: [`src/fogmode/adapters/aws/eventbridge.py`](../src/fogmode/adapters/aws/eventbridge.py) calls `put_events(...)` and fails loudly if `FailedEntryCount > 0`.
4. **One routing rule (`RiskChangedRule`)**: forwards matching events to `AlertDispatcherFunction` with `RetryPolicy` and `DeadLetterConfig: FailureDLQ`.

## Why Chosen Over Two Alternatives
1. **Direct Lambda-to-Lambda `invoke()`**: couples producer to consumer (violates Open/Closed Principle) and makes adding Slack/SMS/metrics require editing core code.
2. **SQS queue directly**: great for work queues where one worker drains jobs, less natural for **content-based pub/sub routing** where multiple independent services react to the same domain event with different filter patterns.

## Limits, Costs, and Failure Modes
- **EventBridge Scheduler**: **14 million free invocations/month**; after that $1.00/million.
- **Custom Event Bus**: **$1.00 per million custom events** published (metered in **64 KB chunks**).
- **At-least-once delivery**: EventBridge can deliver the exact same `RiskChanged` event more than once → handled by `alert_dispatcher`'s transactional dedupe.
- **Order not strictly guaranteed**: events can arrive slightly out of order → our alerts carry timestamps and state transition counts (`trip-1:AT_RISK:2`).
- **Silent `PutEvents` partial failures**: `put_events()` returns HTTP 200 even if an entry fails! You *must* check `FailedEntryCount` (we do!).

## 5 Interview Questions & Answers
1. **Q: Why use a custom EventBridge bus instead of the `default` bus?**
   *A:* Domain isolation, cleaner IAM scoping (only `fogmode-bus` allowed), and zero chance of colliding with AWS service events.
2. **Q: How does `put_events` report a rejected event?**
   *A:* Not with an exception—it returns HTTP 200 with `FailedEntryCount > 0`. Always inspect that field.
3. **Q: How do you add a Slack notification channel without touching `risk_evaluator`?**
   *A:* Add a new Lambda (or API Destination) and a second EventBridge rule matching `fogmode.risk` / `RiskChanged` on `fogmode-bus` (Open/Closed Principle).
4. **Q: Why does Fog Mode need a 1-minute schedule on `risk_evaluator` in addition to DynamoDB Streams?**
   *A:* Because *silence is information*! If a train stops transmitting, no database write happens, so the Stream stays silent—the timer forces re-evaluation as staleness grows.
5. **Q: What happens if `alert_dispatcher` is throttled when EventBridge tries to invoke it?**
   *A:* EventBridge retries according to `RetryPolicy` (up to 3 attempts / 1800 s here) and then routes the event to `FailureDLQ` (SQS).

## Mini-Exercise
Trace what happens if you add a `MetricsArchiverLambda` that subscribes to `fogmode.risk` with pattern `{"detail": {"level": ["BROKEN"]}}`. Which files change? (Hint: zero Python files in `src/fogmode/core/` or `risk_evaluator.py`!)
