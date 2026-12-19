# 14 — Hackathon Pitch Kit & 15 Hardest Judge Questions

## 3-Minute Pitch Script
- **0:00–0:30 (Hook)**: *"You're taking two trains home. Train 1 is late. Every app today uses a fixed rule like 'delay > 5 min'—which cries wolf on noisy blips and stays silent when data goes dark. We built **Fog Mode**: an uncertainty-aware connection alert engine on AWS EventBridge, Lambda, DynamoDB Streams, and SNS."*
- **0:30–1:15 (The Core Math)**: *"Instead of fixed minutes, we model slack $S = D_2 - (A_1 + T)$ as independent normal distributions. When updates stop, variance grows with time stale. When platforms aren't announced, transfer mean and spread widen. We compute exact $P(\text{miss}) = \Phi(-\mu_S/\sigma_S)$ with Python's `math.erf`, compare it to a Bayes cost threshold (`R=2.0 → 33.3%`), and guard it with a Schmitt trigger so alerts never flap."*
- **1:15–2:20 (Live Demo)**: Run the 3 buttons in [`DEMO.md`](../DEMO.md):
  1. *False Alarm Avoided*: `5.5 min` delay, fresh, platform known → holds at `WATCH`, no frantic email.
  2. *Early Alert*: `6.5 → 7.5 min`, unannounced platform → fires `AT_RISK` with "why" + next catchable trains. Drag staleness slider to show `±1σ` widening!
  3. *Cancellation*: instant `BROKEN` bypassing debounce.
- **2:20–2:45 (Evidence)**: *"Across 4,000 simulated patchy-feed trips, Fog Mode slashes missed alerts 6.4× vs 'only when impossible' (5.8%→0.9%), cuts false alarms 29 points vs 'delay > 5 min' (76.2%→47.3%), cuts flapping by 53%, and achieves the lowest expected cost per trip (0.2617)."*
- **2:45–3:00 (Close)**: *"Pure Python core, zero AWS imports, 26 passing tests including Hypothesis & moto E2E, one `sam deploy` for under \$0.05/hackathon."*

---

## 7-Minute Deep-Dive Script
Add these 4 minutes between Live Demo and Close:
- **+1.5 min (Architecture Walkthrough)**: Walk the Mermaid diagram—explain *why* `TrainStatus` uses conditional writes on `observedAtEpochMs` (blocks out-of-order noise before the Stream even fires), *why* `TripWatch` is a reverse index ($O(\text{watchers})$), and *why* `risk_evaluator` has **both** a DynamoDB Stream and a 1-min schedule (silence is information).
- **+1.0 min (Reliability & Clean Architecture)**: Show `src/fogmode/core/` (zero `boto3`), `TransactWriteItems` sentinel dedupe in `Alerts`, SQS `FailureDLQ`, CloudWatch EMF metrics, and least-privilege IAM per Lambda.
- **+1.0 min (Evaluation & Tuning)**: Show `evaluation/tune.py` output explaining *why* `R=2.0, debounce=2` beat other ratios cleanly (`exit=20%` above `WATCH=14%`).
- **+0.5 min (Practical Realism)**: Mention SNS Email over SMS (sandbox + India DLT rules in `ap-south-1`/`ap-south-2`) and the clean `FeedPort` swap path to GTFS-Realtime.

---

## The 15 Hardest Questions Judges Could Ask (+ Strong Answers)

1. **"Why not just use an ML model?"**
   *A:* With no real labeled dataset provided, ML would overfit synthetic assumptions and become a black box. Our analytical Normal model is interpretable, provably monotonic (verified with Hypothesis), runs in microseconds with zero deps, and explains the exact numbers behind every alert.
2. **"Aren't Leg 1 delay and Leg 2 delay correlated during a corridor disruption?"**
   *A:* Great catch—yes, in storms both legs can delay together, which makes independence conservative (slightly overestimates variance vs positive covariance). With historical operator data, we'd add a $-2\operatorname{Cov}(A_1, D_2)$ term inside $\sigma_S^2$.
3. **"Why is your false-alarm rate 47.3% in the benchmark? Isn't that high?"**
   *A:* It's honest under our 30-min random-walk fog where `R = 2.0` says missing a train hurts 2× as much as an alert. Notice it beats `delay > 5 min` by **28.9 points** (76.2%→47.3%), cuts missed alerts **6.4×** vs waiting until impossible (5.8%→0.9%), and achieves the **lowest total expected cost** (`0.2617`).
4. **"Why is `Median Lead Time` ~34 minutes for all three policies?"**
   *A:* Because our synthetic trip horizon starts 30 minutes before arrival with 5 stops remaining, so random-walk variance + incidents fire early; the real separation shows in MAR, FAR, flapping, and cost. We explicitly flag that in the README instead of hiding it.
5. **"What happens if two identical EventBridge events arrive simultaneously?"**
   *A:* `alert_dispatcher` runs a DynamoDB `TransactWriteItems` with a sentinel dedupe item (`attribute_not_exists(tripId)`). Only the first succeeds; the second gets `ConditionalCheckFailed` and exits cleanly without calling SNS.
6. **"What if your feed delivers a 10-minute-old delayed packet?"**
   *A:* `TrainStatus.put_item` enforces `observedAtEpochMs < :new_obs`. DynamoDB rejects the stale packet atomically, so no Stream event fires and risk never regresses.
7. **"Why not send SMS alerts? Commuters check SMS faster than email."**
   *A:* AWS SNS SMS starts in a sandbox (max 10 verified numbers) and India requires TRAI DLT registration restricted to `ap-south-1`/`ap-south-2`. Email works universally for demos, and Open/Closed means adding SMS/Slack/push later only adds a subscriber.
8. **"You used `Scan` in `list_active_trips()`. Won't that blow up at scale?"**
   *A:* Yes at >1,000 active trips—which is why ADR-004 explicitly documents the GSI upgrade (`GSI1PK="ACTIVE"`, `GSI1SK=tripId`) to turn that into a fast `Query`.
9. **"Your Function URL has `AuthType: NONE`. Isn't that insecure?"**
   *A:* Intentional hackathon tradeoff (ADR-010): zero auth friction for judges. Before public launch we'd put API Gateway + JWT/Cognito + WAF rate limiting in front.
10. **"Why separate `risk_evaluator` from `alert_dispatcher` with a custom EventBridge bus?"**
    *A:* Decoupling (OCP) and failure isolation. Evaluating risk doesn't care how alerts are delivered; a slow or broken notifier won't drop evaluations, and adding a Slack consumer requires zero code edits in `risk_evaluator`.
11. **"What happens if a Lambda crashes during an async alert?"**
    *A:* EventBridge retries up to 3 times (`MaximumEventAgeInSeconds: 1800`), Lambda retries up to 2 times, stream batches bisect on error (`BisectBatchOnFunctionError: true`), and unrecoverable events land in `FailureDLQ` (14-day retention).
12. **"Can a user actually swap in real train data?"**
    *A:* Yes—implement `FeedPort` (or configure our existing `GtfsRtFeed` parser with any official operator GTFS-RT feed) and inject it in `feed_ingest.py` / `risk_evaluator.py`. Zero core changes.
13. **"Why is `cost_ratio = 2.0` hard-coded? Different trips have different stakes!"**
    *A:* True—the *last* train home should have `R = 5.0` while a 10-minute metro has `R = 1.2`. It's already a single field in `EngineConfig`; promoting it to a per-trip attribute in `Trips` is a 10-line extension.
14. **"How much does this cost to keep running?"**
    *A:* Under \$0.05 for a 48h hackathon (Lambda, Scheduler, Streams, SNS email, SQS DLQ, and CloudWatch Logs are all inside Always Free / free tiers; only On-Demand DynamoDB and custom EventBridge events cost pennies). `sam delete` drops ongoing cost to \$0.00.
15. **"What did testing catch that you didn't expect?"**
    *A:* Three real bugs: (1) `consec_at_risk` had a dead ternary branch advancing on stale ticks; (2) monotonic `WATCH → AT_RISK` was initially miscounted as "flapping" in the harness; (3) `mypy --strict` caught an `int`/`str` logging type mismatch and `Trip | None` narrowing before runtime!

---

## What I Would Build With Another Month
1. **Per-trip `cost_ratio` slider** ("last train home" vs "plenty of trains").
2. **Real GTFS-Realtime connector** with protobuf decoding + scheduled timetable import + station platform graph.
3. **Correlated delay modeling** (estimate $\operatorname{Cov}(A_1, D_2)$ from historical corridor disruptions) and **empirical calibration** using Brier score / reliability diagrams.
4. **GSI for active trips** + **API Gateway + Cognito auth** + **CloudWatch Alarms** on `FailureDLQ` depth > 0.
5. **Web Push / Telegram / WhatsApp** subscribers plugged straight into `FogModeEventBus` / `FogModeAlertsTopic` (zero core edits!).
