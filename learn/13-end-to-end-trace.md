# 13 — One Request Traced End-to-End (Real Numbers!)

Follow **one commuter's trip** from clicking **"Start Watching Trip"** to the email landing in their inbox—naming every single service hop!

**Scenario:**
- Trip `trip-e2e`: `EX101` (`Westgate 18:00 → Central 18:30`, Plat 4, 4 stops) → `BR202` (`Central 18:42 → Homeford 19:15`, Plat 9, 3 stops).
- Scheduled transfer gap: **12.0 min**.
- Profile: `different_platform` + `normal` pace (`5.5 ± 1.5 min`).
- Email: `rider@example.com`.

---

### Hop 1 — Browser → `trip_api` Lambda (Function URL)
1. User clicks **Start Watching Trip**. Browser sends `POST /trips` over HTTPS.
2. `trip_api` validates: `leg1.destination ("Central") == leg2.origin ("Central")`, `18:42 > 18:30`, valid email.
3. Writes `Trips` (`PK="trip-e2e"`, `expiresAt = now + 7d`).
4. Writes **two** reverse-index entries to `TripWatch`:
   - `("EX101#2026-12-19", "trip-e2e", leg=1)`
   - `("BR202#2026-12-19", "trip-e2e", leg=2)`
5. Calls `sns.subscribe(TopicArn=fogmode-alerts, Protocol="email", Endpoint="rider@example.com", FilterPolicy={"tripId":["trip-e2e"]})`.
6. Rider gets one confirmation email from AWS and clicks **Confirm subscription**.
7. Initial assessment at `18:00` (0 min delay, fresh): `mean_slack = +6.5 min`, `P(miss) ≈ 1.2%` → **`SAFE`** (no alert sent).

---

### Hop 2 — EventBridge 1-min Clock → `feed_ingest` Lambda
At `18:05`:
1. EventBridge `PollEveryMinute` invokes `feed_ingest`.
2. `feed_ingest` reads active trips (`Trips`), collects `{"EX101#2026-12-19", "BR202#2026-12-19"}`.
3. Calls `SimulatedFeed.fetch_updates(...)` which returns:
   - `EX101`: `observedAt=18:05:00`, `delay=+6.5 min`, `stops=3`, `platform_announced=False`!
   - `BR202`: `observedAt=18:05:00`, `delay=0.0 min`, `stops=2`, `platform_announced=True`.
4. Calls `TrainStatus.put_item` with `ConditionExpression: attribute_not_exists(observedAtEpochMs) OR observedAtEpochMs < :new_obs`.
   - Both succeed! (If a lagged duplicate from `18:03` showed up next, DynamoDB would reject it right here and emit **no** Stream event.)

---

### Hop 3 — DynamoDB Stream → `risk_evaluator` Lambda
1. Writing `EX101#2026-12-19` triggers `TrainStatusTable` Stream (`INSERT`).
2. Lambda Event Source Mapping hands the batch to `risk_evaluator`.
3. `_extract_train_keys_from_stream` returns `["EX101#2026-12-19"]`.
4. Queries `TripWatch` by `PK="EX101#2026-12-19"` → finds `["trip-e2e"]` in $O(1)$ lookup (no `Trips` table scan!).
5. Loads `trip-e2e`, latest `EX101` obs, latest `BR202` obs, and candidate replacement trains.
6. Calls pure `evaluate_trip(...)`:
   - `leg1_sd = 1.75 min` (0 min stale, 3 stops)
   - `leg2_sd = 0.87 min`
   - `transfer = 7.5 ± 2.19 min` (unannounced platform penalty `+2.0` mean, `+1.6` SD!)
   - `mean_slack = 12.0 - (6.5 + 7.5) = -2.0 min`
   - `sd_slack = sqrt(1.75² + 2.19² + 0.87²) = 2.94 min`
   - **`P(miss) = Phi(+2.0 / 2.94) = 75.2%`** (above `33.3%`, below `80%` immediate).
   - Check #1 above threshold → debounce holds `AT_RISK`, emits **`WATCH`** (soft heads-up)!
7. Persists `risk_state` (`consecutive_above_at_risk = 1`) to `Trips`.
8. At **`18:07`**, update #2 arrives: `delay=+7.5 min`, `stops=2`, still unannounced → `P(miss) = 86.2%`!
   - Now `consecutive_above_at_risk = 2` (and `≥ 80%` immediate!) → level jumps to **`AT_RISK`**.
   - Selects catchable replacements (`ALT-101`, `ALT-102`, `ALT-103`).
   - Calls `EventBridge.put_events` onto `fogmode-bus`:
     `Source="fogmode.risk"`, `DetailType="RiskChanged"`, `idempotency_key="trip-e2e:AT_RISK:2"`.

---

### Hop 4 — EventBridge Custom Bus → `alert_dispatcher` Lambda → DynamoDB + SNS
1. `RiskChangedRule` matches `fogmode.risk` / `RiskChanged` and invokes `alert_dispatcher`.
2. `alert_dispatcher` builds `AlertRecord` and calls `TransactWriteItems` on `Alerts`:
   - Item 1 (guard): `PK="DEDUPE#trip-e2e#trip-e2e:AT_RISK:2"`, `SK="0"` (`attribute_not_exists(tripId)`).
   - Item 2 (log): `PK="trip-e2e"`, `SK="2026-12-19T18:07:00+00:00#<hash8>"`.
3. Transaction succeeds → calls `sns.publish(...)` with `MessageAttributes={"tripId": "trip-e2e", "level": "AT_RISK", "alertKind": "RISK_LEVEL"}`.
4. **If EventBridge retries the same event 5 seconds later**: `TransactWriteItems` fails with `ConditionalCheckFailed` on Item 1 → `alert_dispatcher` logs `AlertsDeduplicated=1` and returns cleanly **without** sending a second email!

---

### Hop 5 — SNS → Traveller's Inbox
SNS checks every subscriber's `FilterPolicy`, matches `{"tripId": ["trip-e2e"]}`, and delivers:
```text
[FOG MODE — AT_RISK] Trip trip-e2e

Summary: Connection at risk: 86% chance of missing (threshold 33%).
Numbers: Leg 1 delay +7.5 min | Leg 2 delay +0.0 min | Transfer 7.5 ± 2.2 min (platform unannounced (+spread)) | Slack -3.0 ± 2.8 min | P(miss) = 86.2%
Freshness: Leg 1 last update 0.0 min ago; Leg 2 last update 2.0 min ago.
What would change this: Fresh data showing miss risk falling below 20% ...

Next catchable services:
  - ALT-101: dep 18:48 UTC (Plat 3) -> arr 19:22 UTC (+7 min vs original plan)
  - ALT-102: dep 19:23 UTC (Plat 4) -> arr 19:57 UTC (+42 min vs original plan)
  - ALT-103: dep 19:58 UTC (Plat 1) -> arr 20:32 UTC (+77 min vs original plan)
```

Also remember: **what if the feed went dead instead of sending `18:07`?**
The `StaleSweepEveryMinute` schedule wakes `risk_evaluator` every 60 s anyway, widening `leg1_sd` every minute until `stale >= 8 min`, emitting one `DATA_LOST` alert (*"live data lost, falling back to timetable"*) and never spamming twice!
