# 12 — Decision Log (Every Choice, Alternative & Tradeoff)

When judges ask *"Why did you pick X instead of Y?"*, every answer is right here.

| # | Decision | What We Chose | Alternatives Rejected | Tradeoff |
|---|---|---|---|---|
| 1 | Architecture | Ports & Adapters (pure Python core, zero AWS imports) | `boto3` inside Lambda handlers | More files, massively cleaner tests & local dev |
| 2 | Uncertainty Math | Independent Normal + exact `math.erf` CDF | Fixed `delay > 5 min`; Monte Carlo; ML model | Sub-microsecond, zero deps, explainable; ignores cross-leg correlation (documented limit) |
| 3 | Threshold Rule | Bayes cost rule `p > 1/(1+R)` with tuned `R = 2.0` | Hand-guessed `50%` or `delay > 5 min` | Ties threshold directly to user pain; `R` is easy to personalize per trip |
| 4 | Anti-Flap Policy | Schmitt trigger (`33.3%` entry, `20.0%` exit) + debounce `2` | Immediate flip at one threshold | ~1 min extra latency on mild spikes; cuts flapping by 53% |
| 5 | Out-of-Order Defense | DynamoDB conditional write on numeric `observedAtEpochMs` | Compare ISO strings; sort in Python | Rejects stale/duplicate writes at DB layer, preventing pointless Stream events |
| 6 | Reverse Lookup | `TripWatch (PK=trainKey, SK=tripId)` | Scan `Trips` on every train update | Extra write on create/delete; makes train-update fan-out $O(\text{watchers})$ |
| 7 | Idempotency | `TransactWriteItems` sentinel row in `Alerts` | Python `set()`; 5th `Idempotency` table | Slightly more complex write; keeps 4-table design & survives retries/concurrency |
| 8 | Compute | 4 thin Lambdas (`arm64`, Python 3.12) | Single monolith Lambda; EC2/ECS | More SAM resources; least-privilege IAM + independent triggers + $0 idle |
| 9 | Event Bus | Classic Custom EventBridge Bus (`fogmode-bus`) | Default bus; direct `lambda.invoke` | Small custom-event fee ($1/M); isolates domain events & satisfies OCP |
| 10 | Stale Detection | 1-min EventBridge schedule + Stream on `risk_evaluator` | Stream only | ~43k idle ticks/mo (free tier!); catches *silence* when trains drop offline |
| 11 | Notification Channel | SNS Email with per-trip `FilterPolicy` | SNS SMS; SES direct | User clicks confirm once; avoids SMS sandbox (10 nums) & India DLT registration |
| 12 | Extra AWS Services | IAM, CloudWatch Logs/EMF (7d retention), SQS DLQ | Skipping DLQ; adding Step Functions/Redis | Minimal extra config; protects failed events & bounds log costs |
| 13 | DynamoDB Billing | `PAY_PER_REQUEST` (On-Demand) | Provisioned 25 WCU/RCU Always Free | Pennies/mo on tiny demo instead of $0.00; zero throttling/capacity tuning |
| 14 | Active Trip Sweep | `Scan` filtered on `active` (demo scale) | Global Secondary Index (GSI) | Documented GSI upgrade path for >1,000 trips (ADR-004) |
| 15 | Frontend Hosting | Self-contained HTML served on `GET /` by `trip_api` | S3 + CloudFront + Route53 | One `sam deploy` = instant HTTPS URL; zero CORS/CDN wait |
| 16 | Function URL Auth | `AuthType: NONE` for hackathon demo | API Gateway + Cognito | Must add API Gateway + JWT/WAF before public production (ADR-010) |
| 17 | Eval Chart | Pure-Python SVG generator (`evaluation/chart.py`) | `matplotlib` / `seaborn` | Instant CI, zero binary bloat, razor-sharp vector chart |
| 18 | Feed Source | Deterministic `SimulatedFeed` + optional `GtfsRtFeed` | Scraping unofficial/private rail APIs | Ethical, legal, reproducible benchmarks; swaps cleanly via `FeedPort` |
