# Fog Mode (railGuard) — System Design

## 0. Assumptions (10 lines)

1. Hackathon window is 48 hours; no live rail feed is provided, so `SimulatedFeed` is the primary feed with an optional GTFS-Realtime adapter.
2. Judging weighs problem fit, technical depth, proper use of the four AWS services, demo quality, and polish.
3. Single-region serverless deployment (default `us-east-1` or `ap-south-1`; configurable at `sam deploy`).
4. Scale target is hackathon/commuter prototype (dozens to low thousands of active trips/day), staying near \$0/month on AWS free/pay-per-use tiers.
5. Alert email is the primary notification channel because SNS SMS requires sandbox exit and country-specific registration (e.g., India DLT on `ap-south-1`/`ap-south-2`).
6. Two-leg trips only (Leg 1 -> transfer station -> Leg 2) on a single service date, with next-service alternatives including next-day fallback.
7. All timestamps are stored and evaluated as timezone-aware UTC ISO-8601 strings; UI formats times cleanly for local/corridor display.
8. Error terms (Leg 1 arrival delay, transfer time, Leg 2 departure delay) are modeled as independent normal distributions; covariance is deferred and flagged as a known simplification.
9. AWS credentials, `sam`, and `aws` CLI are not required to run tests, evaluation harness, or the local Fog Simulator; the user deploys with `DEPLOY.md`.
10. Zero private/unofficial API scraping anywhere in the repo.

---

## 1. Architecture

```mermaid
flowchart LR
    U[Traveller / Demo UI] -->|HTTPS| FURL["trip_api Lambda\n(Function URL)"]
    FURL -->|CRUD + Fog Ctrl| DDB_T[(DynamoDB: Trips)]
    FURL -->|Reverse Index| DDB_W[(DynamoDB: TripWatch)]
    FURL -->|Read Alerts| DDB_A[(DynamoDB: Alerts)]
    FURL -->|Read Status| DDB_S[(DynamoDB: TrainStatus)]

    SCH1["EventBridge Scheduler\n(rate 1 min)"] --> ING["feed_ingest Lambda"]
    ING -->|FeedPort| FEED[SimulatedFeed / GTFS-RT]
    ING -->|Conditional Put\nobservedAt newer| DDB_S

    DDB_S -->|DynamoDB Stream| EVAL["risk_evaluator Lambda"]
    SCH2["EventBridge Scheduler\n(rate 1 min stale sweep)"] --> EVAL
    EVAL -->|Query affected trips| DDB_W
    EVAL -->|Load trip & state| DDB_T
    EVAL -->|Load both legs| DDB_S
    EVAL -->|State change:\nPutEvents RiskChanged| BUS["Custom EventBridge Bus\nfogmode-bus"]

    BUS -->|Rule: RiskChanged| DISP["alert_dispatcher Lambda"]
    DISP -->|Conditional Put\nidempotencyKey| DDB_A
    DISP -->|Publish + Filter Attr\ntripId| SNS["SNS Topic\nfogmode-alerts"]
    SNS -->|Email Filter| EMAIL[Traveller Email]
    SNS -.->|Future Rule/Sub\nOCP| FUTURE[Webhook / Slack / Push]

    EVAL -.->|Async Failure| DLQ[(SQS DLQ)]
    DISP -.->|Async Failure| DLQ
```

### Ports & Adapters (Hexagonal Architecture) + SOLID Mapping

| Principle | Where Applied | Why It Matters |
|---|---|---|
| **Single Responsibility (SRP)** | `probability.py` (math only), `engine.py` (state machine + policy), `alternatives.py` (next-service ranking), `handlers/*.py` (AWS event translation only) | A bug in the normal CDF never touches DynamoDB code; each Lambda stays ~35–70 lines and readable in one sitting. |
| **Open/Closed (OCP)** | SNS topic + per-trip filter policy & custom EventBridge bus rule; `FeedPort` protocol | Adding a Slack/webhook notifier means adding a new EventBridge rule or SNS subscriber, without editing `risk_evaluator` or `alert_dispatcher`. |
| **Liskov Substitution (LSP)** | `MemoryTripRepo` / `DynamoTripRepo`, `SimulatedFeed` / `GtfsRtFeed` | Handlers, tests, local server, and evaluation harness behave identically regardless of whether memory or DynamoDB backs the ports. |
| **Interface Segregation (ISP)** | Separate narrow Protocols: `TripRepository`, `TrainStatusRepository`, `TripWatchRepository`, `AlertRepository`, `EventPublisher`, `NotificationPublisher`, `FeedPort` | `feed_ingest` only depends on `FeedPort` and `TrainStatusRepository`; it never sees SNS or EventBridge. |
| **Dependency Inversion (DIP)** | Core imports zero `boto3` or AWS modules; handlers wire concrete adapters into core use cases (`core/service.py`) | 100% of business logic is unit- and property-testable in milliseconds without network or cloud mocks. |

---

## 2. Data Model & Access Patterns (DynamoDB)

All tables use `PAY_PER_REQUEST` (on-demand) billing for the hackathon prototype (see ADR-003 for Provisioned free-tier tradeoff).

| Table | Partition Key (PK) | Sort Key (SK) | Key Attributes | TTL | Access Patterns |
|---|---|---|---|---|---|
| `Trips` | `tripId` (S) | — | Leg 1 & Leg 2 schedules, `transferProfile`, `walkingPace`, `email`, `riskState` (level, `consecutiveAbove`, `staleNoticeSent`, `lastAlertAt`, `lastObservedAt`), `expiresAt` | `expiresAt` | `GetItem` by `tripId`; `Scan` active trips on 1-min stale sweep (small demo scale; note GSI alternative in ADR-004). |
| `TrainStatus` | `trainKey` = `trainId#serviceDate` (S) | — | `observedAt` (UTC ISO), `receivedAt`, `delayMinutes`, `stopsRemaining`, `platform`, `platformAnnounced`, `cancelled`, `source`, `expiresAt` | `expiresAt` | `GetItem` latest status for a leg; **conditional `PutItem`**: `attribute_not_exists(observedAt) OR observedAt < :new_obs` to reject out-of-order/duplicate updates atomically. |
| `TripWatch` | `trainKey` = `trainId#serviceDate` (S) | `tripId` (S) | `leg` (`1` or `2`), `expiresAt` | `expiresAt` | **Reverse index**: when `TrainStatus` stream emits a change for `trainKey`, `Query` `TripWatch` by `PK = trainKey` to find every affected trip in $O(\text{watching trips})$ instead of scanning `Trips`. |
| `Alerts` | `tripId` (S) | `alertKey` = `<createdAt>#<idempotencyKey>` (S) | `idempotencyKey`, `level`, `reason`, `probabilityMiss`, `nextServices`, `expiresAt` | `expiresAt` | `Query` all alerts for a trip newest-first; idempotent dedupe enforced by checking a deterministic `AlertDedupe` / conditional write (wait: because SK includes `createdAt`, we store `idempotencyKey` with a dedicated `PK = tripId, SK = DEDUPE#<idempotencyKey>` guard row using `TransactWriteItems` or store `SK = idempotencyKey`? **Better & simpler**: use `SK = alertId`? Wait—prompt explicitly specifies `Alerts (PK tripId, SK timestamp, TTL)`. To satisfy both chronological listing and strict atomic dedupe without a 5th table, `alert_dispatcher` writes an `idempotencyKey` sentinel item in `Alerts` (`PK = DEDUPE#<tripId>#<idempotencyKey>`, `SK = "0"`) conditionally inside `TransactWriteItems` alongside the chronological alert row (`PK = tripId`, `SK = <timestamp>#<shortHash>`). Zero extra table, 100% atomic!). |

Wait — verify `TrainStatus` conditional write nuance:
ISO-8601 UTC strings with fixed width (`YYYY-MM-DDTHH:MM:SS.ffffffZ` or integer epoch milliseconds) compare lexicographically safely. We store `observedAtEpochMs` (Number) **and** `observedAt` (ISO string) so DynamoDB's numeric comparison `observedAtEpochMs < :new_obs_ms` is immune to timezone offset or fractional-second formatting bugs.

---

## 3. Core Algorithm (Uncertainty-Aware Risk Engine)

### 3.1 Random Variable Model

Define **slack** $S$ (minutes) as the spare time at the transfer station:

$$S = D_2 - (A_1 + T)$$

where:
- $A_1 \sim \mathcal{N}(\mu_{A1}, \sigma_{A1}^2)$: Leg 1 expected arrival time (scheduled arrival + latest known delay).
- $T \sim \mathcal{N}(\mu_T, \sigma_T^2)$: Transfer time determined by `(transferProfile, walkingPace)`, with extra mean/SD penalty if arrival platform is unannounced.
- $D_2 \sim \mathcal{N}(\mu_{D2}, \sigma_{D2}^2)$: Leg 2 expected departure time (scheduled departure + latest known delay).

### 3.2 Growing Uncertainty ("Fog")

When updates are patchy, uncertainty **never stays flat** — it grows with staleness and remaining stops:

$$\sigma_{A1}^2 = \sigma_{\text{base}}^2 + (r_{\text{stop}}^2 \cdot \text{stopsRemaining}) + (r_{\text{stale}}^2 \cdot \text{staleMinutes})$$

$$\sigma_{T}^2 = \sigma_{\text{profile,pace}}^2 + \mathbf{1}_{[\text{platform unannounced}]} \cdot \sigma_{\text{plat}}^2$$

$$\sigma_{D2}^2 = \sigma_{\text{base}}^2 + (r_{\text{stop,2}}^2 \cdot \text{stopsRemaining}_2) + (r_{\text{stale,2}}^2 \cdot \text{staleMinutes}_2)$$

(Note: variances add linearly under independence, so standard deviation grows with $\sqrt{\text{minutes stale}}$ — physically matching a Brownian/random-walk drift in arrival time!)

### 3.3 Variance Addition & $P(\text{miss})$

Because $A_1, T, D_2$ are modeled as independent normal variables:

$$\mu_S = \mu_{D2} - \mu_{A1} - \mu_T$$

$$\sigma_S = \sqrt{\sigma_{A1}^2 + \sigma_T^2 + \sigma_{D2}^2}$$

The connection is missed when $S < 0$:

$$P(\text{miss}) = P(S < 0) = \Phi\!\left(\frac{0 - \mu_S}{\sigma_S}\right) = \Phi\!\left(-\frac{\mu_S}{\sigma_S}\right)$$

where $\Phi(z) = \frac{1}{2}\left(1 + \operatorname{erf}\!\left(\frac{z}{\sqrt{2}}\right)\right)$.

### 3.4 Decision Policy

1. **Cancellation short-circuit**: If Leg 1 or Leg 2 is cancelled, immediately enter `BROKEN` ($P(\text{miss}) = 1.0$). If $\mu_S < -\text{broken\_slack\_margin}$ with fresh data (or $P(\text{miss}) \ge p_{\text{broken}}$), enter `BROKEN`.
2. **Cost-based threshold (Bayes decision rule)**:
   Alerting is optimal when expected loss of staying silent exceeds expected loss of a false alarm:
   $$P(\text{miss}) \cdot C_{\text{miss}} > (1 - P(\text{miss})) \cdot C_{\text{false}}$$
   Dividing through by $C_{\text{false}}$ and letting $R = C_{\text{miss}} / C_{\text{false}}$ (cost ratio):
   $$P(\text{miss}) > \frac{1}{1 + R}$$
   Default tuned ratio is set in `src/fogmode/config.py` and justified directly by the evaluation harness results.
3. **Hysteresis & Debounce (Schmitt Trigger)**:
   - Upper entry threshold $p_{\text{high}} = \frac{1}{1+R}$ enters `AT_RISK` after `debounce_count` consecutive fresh evaluations $\ge p_{\text{high}}$, **or immediately** on cancellation / extreme risk ($P \ge p_{\text{immediate}}$).
   - `WATCH` triggers earlier at $p_{\text{watch}} < p_{\text{high}}$ (soft heads-up, no urgent false-alarm panic).
   - Lower exit threshold $p_{\text{low}} < p_{\text{high}}$ is required to drop back from `AT_RISK` to `SAFE` (preventing alert flapping around the threshold when GPS/timetable updates oscillate).
4. **Latest-Useful-Alert Rule**:
   Compute `latest_useful_time` = Leg 1 scheduled/expected arrival minus `decision_lead_minutes` (the last moment a traveller can still meaningfully act—walk toward the exit, rebook, catch an earlier alternate, or message home). When `now` is within `urgency_window_minutes` of `latest_useful_time` (or past it before transfer) and $P(\text{miss}) \ge p_{\text{urgent\_floor}}$, escalate to `AT_RISK` immediately even with imperfect confidence or fewer debounce hits.
5. **Stale Data Fallback**:
   A 1-minute EventBridge scheduled sweep re-evaluates active trips even when no `TrainStatus` write arrives. Because `staleMinutes` increases every minute, $\sigma_S$ widens automatically. If either leg exceeds `stale_fallback_minutes` without an update and a notice hasn't been sent yet, emit a one-time `DATA_LOST` notice ("live data lost, falling back to the timetable") without spamming.
6. **Contradictory & Patchy Feeds**:
   - Out-of-order / duplicate updates are dropped at write time via DynamoDB conditional write (`observedAtEpochMs < :new`).
   - Negative delays or extreme jumps are clamped/flagged explicitly rather than crashing.
   - Contradictory fresh updates (e.g., sudden delay jump > `contradiction_jump_minutes` without cancellation) widen uncertainty temporarily via `contradiction_penalty_sd_min` so one noisy glitch doesn't panic the traveller, while genuinely persistent jumps pass debounce cleanly.
7. **Idempotency & Rate Limiting**:
   - Every `RiskChanged` alert gets a deterministic `idempotencyKey = f"{tripId}:{level}:{bucket}"` where `bucket` is the state transition epoch/reason (or `DATA_LOST:<trainKey>`).
   - `alert_dispatcher` respects `min_alert_cooldown_minutes` for non-escalation repeats (while allowing immediate escalation `SAFE -> AT_RISK`, `* -> BROKEN`).

---

## 4. Architecture Decision Records (ADRs)

| ID | Decision | Chosen | Alternatives Rejected | Tradeoff |
|---|---|---|---|---|
| ADR-001 | Core architecture | Pure Python package (`fogmode.core`) + Ports & Adapters | Putting boto3 directly inside Lambda handlers | Slightly more files, dramatically easier testing, local demo, and teaching. |
| ADR-002 | Compute & Trigger | 4 focused Lambdas + DynamoDB Stream + EventBridge custom bus + Scheduler | (a) Single monolith Lambda polling everything; (b) EC2/ECS always-on container | Slightly higher moving parts vs monolith, but matches failure domains, least-privilege IAM, and scales to zero (\$0 idle). |
| ADR-003 | DynamoDB billing | `PAY_PER_REQUEST` (on-demand) | Provisioned capacity (25 WCU/RCU Always Free) | Provisioned is free under 25 WCU/RCU; on-demand avoids throttling/capacity planning during spikes. For a tiny demo workload, on-demand costs fractions of a cent (\$0.625/M WRUs, \$0.125/M RRUs in `us-east-1`). |
| ADR-004 | Stale-trip sweep lookup | `Trips` Scan (filtered on `active=true`) for demo scale | GSI on `(status, nextEvalAt)` | Adding a GSI adds complexity/cost unnecessary for <1,000 demo trips; document exact GSI upgrade path (`GSI1PK=ACTIVE`, `GSI1SK=tripId`) for production. |
| ADR-005 | Additional AWS services beyond core 4 | **IAM** (required for security), **CloudWatch Logs + EMF metrics** (required for observability), **SQS DLQ** (on-failure destination for async Lambdas) | Skipping DLQ (silently losing failed alerts); adding Step Functions / Redis / RDS | SQS DLQ costs \$0 at low volume (1M free requests/mo) and guarantees failed risk/alert events can be inspected and replayed. |
| ADR-006 | Frontend hosting | Single self-contained `frontend/index.html` served by `trip_api` `GET /` | S3 + CloudFront + Route53 | Eliminates 2 extra AWS services, CloudFront distribution wait (~5 min), and CORS friction during a 48h hackathon. Easily moved to S3+CloudFront later. |
| ADR-007 | Notification channel | SNS Email (`FilterPolicy` on `tripId`) | SNS SMS; SES direct | SMS has sandbox (max 10 verified numbers) and India DLT registration (only `ap-south-1`/`ap-south-2`, PE-ID/Template-ID/Header). SES requires domain/sandbox verification. Email via SNS works out-of-the-box for any demo email after clicking confirm. |
| ADR-008 | Uncertainty model | Independent Normal distribution + closed-form `math.erf` CDF | Monte Carlo inside Lambda; fixed "delay > 5 min" rule; ML classifier | Zero external deps, sub-microsecond execution, exact analytical derivatives/monotonicity, fully explainable numbers in every alert. Assumes independence (documented limit). |
| ADR-009 | Alert deduplication | Transactional sentinel row in `Alerts` table (`PK = DEDUPE#<tripId>#<key>`) | Separate 5th `Idempotency` table; in-memory dict | In-memory fails across Lambda containers/retries. A sentinel row in `Alerts` keeps the 4-table design intact and guarantees atomic at-most-once writes via `TransactWriteItems`. |
| ADR-010 | Function URL Auth | `NONE` with CORS restricted & input validation for hackathon demo | API Gateway + Cognito | Documented tradeoff: for production, add API Gateway + JWT/IAM auth + WAF rate limiting. For a 48h hackathon demo, Function URL removes API Gateway boilerplate and \$0 idle cost. |
| ADR-011 | EventBus choice | Classic Custom EventBridge Bus (`fogmode-bus`) | Default AWS bus; direct Lambda-to-Lambda invoke | Direct invoke couples `risk_evaluator` to `alert_dispatcher` (violates OCP). Custom bus isolates domain events (`fogmode.risk`) from AWS service noise and lets future consumers subscribe via rules. |
| ADR-012 | Evaluation chart format | Pure-Python SVG generator (`evaluation/chart.py`) | `matplotlib` / `seaborn` | Keeps CI and local setup instant with zero binary dependencies and produces razor-sharp vector output for GitHub README rendering. |
