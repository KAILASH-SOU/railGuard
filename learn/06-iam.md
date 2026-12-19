# 06 — AWS IAM (Identity & Access Management)

## What It Is in One Sentence
IAM is AWS's security guard: it decides **who** (a Lambda function, user, or service) is allowed to do **what action** (`PutItem`, `Publish`) on **which exact resource** (`TrainStatusTable`, `fogmode-alerts`).

## The Problem It Solves
If every Lambda had "admin access," a single bug or leaked input in `trip_api` could delete your whole AWS account. **Least privilege** shrinks the blast radius: each function gets *only* the exact keys for its own job.

## How It Works Inside (Simply)
Think of **hotel keycards**:
- A housekeeper's keycard opens guest rooms—not the hotel safe.
- A valet's keycard opens the garage—not guest rooms.
- In AWS, everything starts **denied by default**. You attach an IAM **Role** with JSON **Policies** (`Effect: Allow`, `Action: ...`, `Resource: ...`).
- **No passwords or API keys in code!** Lambda automatically gets temporary rotating credentials from its execution role via environment variables.

## Exactly How Fog Mode Uses It
In [`template.yaml`](../template.yaml), every Lambda has its own minimal policy:
- **`FeedIngestFunction`**: can **read** `Trips` and **only `dynamodb:PutItem`** on `TrainStatus`. Cannot read `Alerts`, cannot send `SNS`, cannot `PutEvents`.
- **`RiskEvaluatorFunction`**: can CRUD `Trips`, read `TrainStatus` & `TripWatch`, and `events:PutEvents` on `FogModeEventBus` only. Cannot send `SNS`.
- **`AlertDispatcherFunction`**: can CRUD `Alerts` and `sns:Publish` on `FogModeAlertsTopic` only. Cannot touch `Trips`.
- **`TripApiFunction`**: CRUD `Trips`/`TrainStatus`/`TripWatch`, read `Alerts`, `PutEvents` on `FogModeEventBus`, and manage SNS email subscriptions on `FogModeAlertsTopic`.
- **`FailureDLQPolicy`**: a **resource-based policy** explicitly letting only rules on our `FogModeEventBus` drop failed events into `FailureDLQ`.

## Why Chosen Over Two Alternatives
1. **Shared single Admin role for all Lambdas**: faster to type once, awful security—violates least privilege and fails any real design review.
2. **Hard-coded AWS access keys in `.env`**: huge leak risk (accidentally committed to GitHub!). IAM roles eliminate static keys entirely.

## Limits, Costs, and Failure Modes
- **Cost**: **Always Free** ($0.00).
- **Most common bug**: `AccessDeniedException` when you add a new DynamoDB action (like `TransactWriteItems`, which checks `PutItem` on `AlertsTable`—already covered by `DynamoDBCrudPolicy`).
- **Overbroad `*` resources**: avoid `Resource: "*"` whenever you have `!Ref` / `!GetAtt` for the exact table/bus/topic ARN.

## 5 Interview Questions & Answers
1. **Q: What does "least privilege" mean here?**
   *A:* Each Lambda only gets the exact actions on the exact resources it needs—nothing more.
2. **Q: Why are there no `AWS_ACCESS_KEY_ID` values inside `src/fogmode/`?**
   *A:* Lambda assumes its IAM Execution Role and receives short-lived automatic credentials from AWS.
3. **Q: What's the difference between an identity-based policy and a resource-based policy?**
   *A:* Identity-based attaches to a role/user (*"this Lambda may publish to X"*). Resource-based attaches to the resource itself (`FailureDLQPolicy`: *"EventBridge rule X may send to this queue"*).
4. **Q: What happens in AWS if no policy explicitly allows an action?**
   *A:* Implicit Deny—AWS blocks the request.
5. **Q: Notice `emit_metric` uses CloudWatch EMF—does it need `cloudwatch:PutMetricData`?**
   *A:* No! It writes JSON to stdout (CloudWatch Logs), saving both an IAM permission and a synchronous network call.

## Mini-Exercise
Look at `FeedIngestFunction` in [`template.yaml`](../template.yaml). Suppose someone tried to sneak an `sns.publish()` call into `feed_ingest.py`. What happens when it runs in AWS?
