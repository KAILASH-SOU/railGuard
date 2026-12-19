# 11 — Complete Code Walkthrough (In Reading Order)

Read the repo in this exact order (innermost pure math → outward to AWS & UI). Every single file has one clear job!

---

### 1. [`src/fogmode/config.py`](../src/fogmode/config.py)
- **Purpose**: Single source of truth for every tunable number in the system (with WHY comments).
- **Key items**: `TransferDistribution`, `EngineConfig`, `DEFAULT_CONFIG`, plus properties `at_risk_threshold` (`1/(1+R)`), `at_risk_exit_threshold`, `watch_exit_threshold`, and `get_transfer_distribution(profile, pace)`.
- **Edge cases**: Rejects `cost_ratio <= 0` and unknown `(profile, pace)` keys with `ValueError`.
- **If removed**: Magic numbers scatter across files and tuning becomes guesswork.

### 2. [`src/fogmode/domain/exceptions.py`](../src/fogmode/domain/exceptions.py)
- **Purpose**: Explicit domain errors (`FogModeError`, `ValidationError`, `NotFoundError`, `FeedError`).
- **If removed**: Handlers wouldn't cleanly map validation errors to HTTP `400` and missing trips to `404`.

### 3. [`src/fogmode/domain/models.py`](../src/fogmode/domain/models.py)
- **Purpose**: Immutable `@dataclass(frozen=True, slots=True)` structures and enums (`TransferProfile`, `WalkingPace`, `RiskLevel`, `AlertKind`, `LegSchedule`, `RiskState`, `Trip`, `TrainObservation`, `ServiceCandidate`, `AlternativeService`, `RiskExplanation`, `RiskAssessment`, `RiskChangedEvent`, `AlertRecord`).
- **Helpers**: `ensure_utc(dt)` (rejects naive datetimes!), `make_train_key(train_id, service_date)`.
- **Edge cases**: Rejects negative `stops_remaining` and `scheduled_arrival <= scheduled_departure`.
- **If removed**: Everything loses type safety and UTC guarantees.

### 4. [`src/fogmode/ports/*.py`](../src/fogmode/ports/)
- `feed.py` (`FeedPort`), `repositories.py` (`TripRepository`, `TrainStatusRepository`, `TripWatchRepository`, `AlertRepository`), `events.py` (`EventPublisher`), `notifications.py` (`NotificationPublisher`).
- **Purpose**: Narrow Python `Protocol` contracts (DIP + ISP).
- **If removed**: Core would have to import `boto3`, breaking local dev, fast unit tests, and clean swaps.

### 5. [`src/fogmode/core/probability.py`](../src/fogmode/core/probability.py)
- `normal_cdf(z)`: Standard normal CDF via `math.erf`.
- `compute_leg_sd(...)`: Sums independent variances (base + stops + clamped staleness + contradiction penalty) and takes `sqrt`.
- `compute_transfer_distribution(...)`: Looks up `(profile, pace)`, adds mean + variance if platform is unannounced.
- `combine_slack_distribution(...)`: Computes `mu_S = D2 - (A1 + T)` and `sd_S = sqrt(v1 + vT + v2)`.
- `probability_miss(mean, sd)`: Computes `Phi(-mean / sd)`, guarding `sd == 0` and clamping floats to `[0, 1]`.
- `bayes_alert_threshold(ratio)`: Returns `1 / (1 + ratio)`.
- **If removed**: We fall back to dumb fixed-delay rules.

### 6. [`src/fogmode/core/alternatives.py`](../src/fogmode/core/alternatives.py)
- `select_alternatives(...)`: Filters out cancelled trains, original Leg 2, and trains leaving before `leg1_expected_arrival + transfer_mean + safety_margin`. Prefers same-day; if none exist, sets `no_service_today=True` and returns tomorrow's first options.
- **If removed**: Alerts say "you'll miss your train!" with zero actionable help.

### 7. [`src/fogmode/core/engine.py`](../src/fogmode/core/engine.py)
- `_stale_minutes(...)`: Age of latest observation (or `trip.created_at` if none yet).
- `_contradiction_penalty(...)`: Extra SD if delay jumps ≥ 12 min without cancellation.
- `_build_explanation(...)`: Plain-language `summary`, `numbers`, `freshness`, `what_would_change`.
- `_decide_next_level(...)`: Schmitt-trigger hysteresis + debounce + cancellation/high-P/urgency short-circuits.
- `_cooldown_allows_emit(...)`: Escalations always emit immediately; same-level/downgrades respect `min_alert_cooldown_minutes`.
- `evaluate_trip(...)`: Main pure deterministic entry point producing `RiskAssessment` + `next_risk_state`.
- **Edge cases**: Missing `obs` falls back to timetable (`delay=0`, `stops=total_stops`) with growing staleness; `stale_notice_sent` emits `DATA_LOST` once per outage and resets once fresh data returns.
- **If removed**: Heart of Fog Mode disappears.

### 8. [`src/fogmode/core/service.py`](../src/fogmode/core/service.py)
- Use-case orchestrators tying ports to `engine.py`: `create_trip`, `delete_trip`, `ingest_feed_updates`, `evaluate_and_publish_trip`, `evaluate_train_update`, `evaluate_stale_sweep`, `dispatch_risk_event`, `format_alert_message`.
- **Edge cases**: Validates matching transfer station, chronological leg times, and email format; handles missing trip gracefully in stream evaluation (`NotFoundError` / skip).

### 9. [`src/fogmode/serialization.py`](../src/fogmode/serialization.py)
- Pure dict ↔ domain object converters shared by DynamoDB, EventBridge, and HTTP JSON responses.
- **If removed**: Serialization code gets copy-pasted and drifts across 3 adapters.

### 10. [`src/fogmode/adapters/simulated_feed.py`](../src/fogmode/adapters/simulated_feed.py) & [`gtfs_rt_feed.py`](../src/fogmode/adapters/gtfs_rt_feed.py)
- `SimulatedFeed`: Deterministic `random.Random(seed)` feed with `FogProfile` (dropout, lag, reorder, duplicate, delay, platform, cancel) and realistic timetable + next-day candidates.
- `GtfsRtFeed`: Optional standard GTFS-Realtime JSON dict adapter (no private scraping).

### 11. [`src/fogmode/adapters/memory_store.py`](../src/fogmode/adapters/memory_store.py)
- In-memory fakes matching AWS adapter semantics (including conditional write & idempotency) for tests, benchmark, and `local_server.py`.

### 12. [`src/fogmode/adapters/aws/`](../src/fogmode/adapters/aws/)
- `dynamo.py`: Conditional `PutItem` on `observedAtEpochMs`, `TripWatch` reverse-index `Query`, TTL `expiresAt`, transactional dedupe sentinel in `Alerts`.
- `eventbridge.py`: `put_events` to custom bus checking `FailedEntryCount`.
- `sns.py`: Single-topic `publish` with `tripId` `MessageAttributes` + `ensure_email_subscription` with `FilterPolicy` + `remove_trip_subscriptions`.
- `telemetry.py`: Structured JSON logs + CloudWatch EMF custom metrics.

### 13. [`src/fogmode/handlers/`](../src/fogmode/handlers/)
- `trip_api.py`: Function URL router + static HTML serving + `/simulate/push` + `/simulate/curve`.
- `feed_ingest.py`: 1-min schedule → `ingest_feed_updates`.
- `risk_evaluator.py`: DynamoDB Stream (`INSERT`/`MODIFY` deduped per batch) OR 1-min schedule stale sweep.
- `alert_dispatcher.py`: EventBridge rule → `dispatch_risk_event` (atomic idempotent write → SNS).

### 14. [`evaluation/`](../evaluation/)
- `harness.py`: 4,000-trip random-fog simulator comparing Fog Mode vs 2 naive baselines.
- `tune.py`: Sensitivity sweep justifying `R = 2.0` and `debounce = 2`.
- `chart.py`: Zero-dependency SVG bar chart generator → `docs/eval_comparison.svg`.

### 15. [`frontend/index.html`](../frontend/index.html) & [`local_server.py`](../local_server.py)
- Zero-build dark UI with trip form, Fog Simulator sliders, live SVG risk curve with dashed thresholds, next services table, alert log, and 3 one-click demo presets.
- `local_server.py` runs the exact same handlers on `http://127.0.0.1:8000` with zero AWS.
