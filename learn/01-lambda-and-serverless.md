# 01 — AWS Lambda & Serverless

## What It Is in One Sentence
AWS Lambda runs a single function you wrote *only* when an event triggers it, billing you by the millisecond and shutting down to zero when idle.

## The Problem It Solves
Normally, if you want a web API and a background worker that checks trains every minute, you rent a Linux server (EC2) running 24/7, patch the OS, keep Python alive with `systemd`, and pay even at 3:00 AM when nobody rides a train. Lambda eliminates the server you manage—you just upload `handler(event, context)`.

## How It Works Inside (Simply)
Think of a **vending machine vs a full-time chef**:
- A server is a full-time chef standing in your kitchen getting paid every hour whether anyone orders food or not.
- Lambda is a vending machine (really a tiny Firecracker micro-VM). When an HTTP request or timer event arrives:
  1. **Cold start** (first time in a while, ~100–300 ms for Python): AWS spins up a tiny container, loads your code, and calls `lambda_handler(event, context)`.
  2. **Warm invocation** (subsequent requests): AWS reuses that container—just calls `lambda_handler` directly in a few milliseconds.
  3. After a few minutes of quiet, AWS destroys the container and stops billing you.
- **Synchronous vs Asynchronous**:
  - Synchronous (Function URL): caller waits for your `return {...}`.
  - Asynchronous (EventBridge / Schedule): caller hands off the event, Lambda retries up to 2 times on crash, and if it still fails, sends the payload to an **on-failure destination** (`SQS FailureDLQ`).

## Exactly How Fog Mode Uses It
Four small functions (each ~40–100 lines), defined in [`template.yaml`](../template.yaml):
1. [`trip_api.py`](../src/fogmode/handlers/trip_api.py) — HTTPS Function URL serving the UI (`GET /`), trip CRUD, and Fog Simulator endpoints.
2. [`feed_ingest.py`](../src/fogmode/handlers/feed_ingest.py) — wakes every 1 minute, pulls `FeedPort`, writes newer train observations.
3. [`risk_evaluator.py`](../src/fogmode/handlers/risk_evaluator.py) — wakes on DynamoDB Stream *and* every 1 minute (stale sweep), computes risk, emits `RiskChanged`.
4. [`alert_dispatcher.py`](../src/fogmode/handlers/alert_dispatcher.py) — wakes on `RiskChanged`, writes `Alerts` atomically, publishes to SNS.

Notice `lambda_handler` in every file is tiny—it just wires `boto3` adapters into pure functions in [`src/fogmode/core/`](../src/fogmode/core/).

## Why Chosen Over Two Alternatives
1. **EC2 (always-on VM)**: costs money 24/7, requires OS patching, SSH keys, systemd, and manual scaling. Total overkill for a hackathon commuter app.
2. **ECS/Fargate containers**: great for long-running services or heavy ML models, but heavier Docker build/deploy boilerplate and higher idle cost than Lambda's free tier.

## Limits, Costs, and Failure Modes
- **Always Free Tier**: 1M requests + 400,000 GB-seconds/month (256 MB × 1,600,000 sec ≈ 18.5 full CPU-days!).
- **Max timeout**: 15 minutes (ours uses `15` seconds).
- **Stateless**: global variables may disappear between calls (never store trips or dedupe keys in a Python dict in Lambda!).
- **At-least-once delivery** on async triggers: your code *can* be called twice for the same event → solved with idempotency in `Alerts`.
- **Cold start**: minimal for Python 3.12 with zero heavy runtime deps (`arm64` Graviton).

## 5 Interview Questions & Answers
1. **Q: Why does a Lambda handler put business logic in a separate package?**
   *A:* Testability and portability (DIP). We run 100% of our core unit/property tests in milliseconds without AWS, and local dev runs the exact same handlers.
2. **Q: What's the difference between a cold start and a warm start?**
   *A:* Cold start initializes a new execution environment and runs top-level imports; warm start reuses the environment and only runs the handler function.
3. **Q: Can you store a deduplication `set()` in a global variable in Lambda?**
   *A:* No! Concurrent containers don't share RAM and recycled containers lose globals. Dedupe must live in persistent atomic storage (our DynamoDB `TransactWriteItems`).
4. **Q: What happens if an asynchronously invoked Lambda throws an exception?**
   *A:* Lambda retries up to 2 times by default; if all fail, it forwards the failure record to the configured `OnFailure` SQS DLQ.
5. **Q: Why did Fog Mode split into 4 Lambdas instead of 1 monolith?**
   *A:* Least-privilege IAM per job (`feed_ingest` cannot publish to SNS; `alert_dispatcher` cannot touch `Trips`), isolated failure domains, and independent triggers (HTTP vs Stream vs EventBus).

## Mini-Exercise
Look at [`src/fogmode/handlers/feed_ingest.py`](../src/fogmode/handlers/feed_ingest.py). If we replaced `SimulatedFeed` with a live HTTP GTFS-RT feed, which *single* line inside `lambda_handler` changes—and do `risk_evaluator` or `alert_dispatcher` need any edit?
