# 04 — DynamoDB Streams

## What It Is in One Sentence
A DynamoDB Stream is an ordered, append-only change log attached to a DynamoDB table that automatically triggers a Lambda function every time an item is inserted, modified, or deleted.

## The Problem It Solves
Imagine `feed_ingest` just saved a new delay for `EX101`. How does `risk_evaluator` know it happened?
- **Bad way**: `risk_evaluator` polls DynamoDB every 5 seconds asking *"anything new?"* (wastes reads, adds delay).
- **Good way**: `TrainStatus` emits a Stream record the instant a *newer* observation passes the conditional write—and *nothing* fires when a stale/duplicate observation is rejected!

## How It Works Inside (Simply)
Think of a **restaurant ticket rail** or a **Kafka topic built into your table**:
- Whenever `TrainStatus` accepts an `INSERT` or `MODIFY`, DynamoDB appends a small JSON record containing `eventName`, `NewImage`, and `OldImage` (because we set `StreamViewType: NEW_AND_OLD_IMAGES`).
- Lambda's **Event Source Mapping** polls the stream shard(s) behind the scenes, groups up to `BatchSize: 25` records, and invokes `RiskEvaluatorFunction`.
- **Bisect on error**: We enabled `BisectBatchOnFunctionError: true`. If 1 bad record poisons a batch of 25, AWS splits the batch in half repeatedly to isolate the bad apple and sends *only* that failure to `FailureDLQ`!

## Exactly How Fog Mode Uses It
1. Enabled on `TrainStatusTable` in [`template.yaml`](../template.yaml) (`StreamViewType: NEW_AND_OLD_IMAGES`).
2. Connected to `RiskEvaluatorFunction` (`StartingPosition: LATEST`, `BatchSize: 25`, `MaximumRetryAttempts: 2`, `BisectBatchOnFunctionError: true`, `OnFailure: FailureDLQ`).
3. Parsed in [`src/fogmode/handlers/risk_evaluator.py`](../src/fogmode/handlers/risk_evaluator.py) by `_extract_train_keys_from_stream`, which deduplicates keys within a batch (`dict.fromkeys(keys)`) so 5 rapid updates for the same train in one batch only evaluate each trip once!

## Why Chosen Over Two Alternatives
1. **Calling `risk_evaluator` directly from `feed_ingest`**: tightly couples ingestion to evaluation and loses automatic batching + retry isolation.
2. **Polling `TrainStatus` on a timer alone**: adds latency (up to 60s even when a fresh cancellation arrives) and wastes DynamoDB reads checking unchanged trains. (We *do* still keep a 1-min timer *specifically* to detect **silence** / stale data!)

## Limits, Costs, and Failure Modes
- **Retention**: Stream records live for **24 hours**, then expire automatically.
- **Cost**: **2.5M free read requests/month**; standard Lambda Event Source Mappings have **no extra stream-read charge** per current AWS pricing docs.
- **Ordering**: ordered *per item key* inside a shard, not globally across all trains.
- **Duplicate/retry risk**: if a batch partially fails without `BisectBatchOnFunctionError` or `ReportBatchItemFailures`, the whole batch retries. Our idempotent `Alerts` table handles any duplicate evaluation cleanly.

## 5 Interview Questions & Answers
1. **Q: Why does a rejected conditional write in `TrainStatus` save compute downstream?**
   *A:* Because a failed `PutItem` never modifies the table, so it never emits a Stream record—stale/duplicate feed noise stops dead at the DB gate!
2. **Q: What does `NEW_AND_OLD_IMAGES` mean?**
   *A:* Each stream record includes both the item before the write (`OldImage`) and after (`NewImage`), plus the key.
3. **Q: Why keep a 1-minute schedule *and* a DynamoDB Stream on `risk_evaluator`?**
   *A:* Streams react instantaneously to *new data*; the schedule catches *missing data* (fog/outages) where no writes happen.
4. **Q: What does `BisectBatchOnFunctionError: true` do?**
   *A:* Splits a failing stream batch in half recursively so one malformed record doesn't block or drop healthy records beside it.
5. **Q: What does `StartingPosition: LATEST` mean vs `TRIM_HORIZON`?**
   *A:* `LATEST` starts reading only changes happening after the trigger is created; `TRIM_HORIZON` starts from the oldest record still in the 24-hour stream.

## Mini-Exercise
Look at `_extract_train_keys_from_stream` in [`risk_evaluator.py`](../src/fogmode/handlers/risk_evaluator.py). Why does it ignore `REMOVE` events? (Hint: think about what triggers `REMOVE` when `expiresAt` TTL expires!)
