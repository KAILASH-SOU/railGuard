# Fog Mode (`railGuard`)

> **You're taking two trains home and your first train is running late. Enter both legs of the trip and get a heads-up if your connection is at risk, with the next service you could take.**

### The Hard Part
**Deciding *when* to send an alert when train updates are patchy and the time it takes to change platforms varies.**

Fixed rules (`delay > 5 min`) flood travellers with false alarms on noisy blips; waiting until the connection is mathematically impossible leaves zero time to act.

### The Solution
**Fog Mode** models slack $S = D_2 - (A_1 + T)$ as a sum of independent normal distributions whose uncertainty **grows with time since the last update and remaining stops**. It computes $P(\text{miss}) = \Phi(-\mu_S / \sigma_S)$ with zero external math libraries, then applies a **Bayes cost-based threshold**, a **Schmitt-trigger hysteresis/debounce loop**, a **latest-useful-alert urgency rule**, and a **1-minute stale-data sweep**—deployed end-to-end on AWS **EventBridge, Lambda, DynamoDB (+ Streams), and SNS**.

---

## Evidence: 4,000-Trip Patchy-Feed Benchmark

Reproduce anytime with `python -m evaluation.harness && python -m evaluation.chart` (seed `2026`, `R = 2.0`, `AT_RISK ≥ 33.3%`, exit `< 20.0%`, debounce `2`). Raw output lives in [`evaluation/results.json`](evaluation/results.json).

| Policy | False-Alarm Rate ↓ | Missed-Alert Rate ↓ | Median Lead Time ↑ | Flapping Rate ↓ | Expected Cost / Trip ↓ |
|---|---:|---:|---:|---:|---:|
| **Fog Mode** (uncertainty + Schmitt + urgency) | **47.3%** | **0.9%** | 33.8 min | **16.1%** | **0.2617** |
| Baseline 1: Fixed `delay > 5 min` | 76.2% | 4.0% | 34.7 min | 34.5% | 0.4457 |
| Baseline 2: Only when already impossible | 42.9% | 5.8% | 34.0 min | 24.6% | 0.2835 |

![Fog Mode vs Naive Baselines](docs/eval_comparison.svg)

- **6.4× fewer missed alerts** than "Only when already impossible" (`5.8% → 0.9%`).
- **28.9 percentage points fewer false alarms** than "Fixed `delay > 5 min`" (`76.2% → 47.3%`).
- **53% less flapping** than "Fixed `delay > 5 min`" and **35% less** than "Only when already impossible".
- **Lowest expected cost per trip** (`0.2617`, using the exact same `R = 2.0` cost ratio for all three policies).

> **Honest note on lead time:** In the 30-minute synthetic horizon, trains start with 5 stops ahead so random-walk variance triggers early heads-ups (~34 min before actual delayed arrival across all three policies). In live demo incidents (`DEMO.md`), lead time adapts directly to the `decision_lead_minutes` urgency window.

---

## Architecture

```mermaid
flowchart LR
    U[Traveller / Fog Simulator UI] -->|HTTPS| FURL["trip_api Lambda\n(Function URL)"]
    FURL --> DDB_T[(DynamoDB: Trips)]
    FURL --> DDB_W[(DynamoDB: TripWatch)]
    FURL --> DDB_A[(DynamoDB: Alerts)]
    FURL --> DDB_S[(DynamoDB: TrainStatus)]

    SCH1["EventBridge Schedule\nrate(1 minute)"] --> ING["feed_ingest Lambda"]
    ING -->|FeedPort| FEED[SimulatedFeed / GTFS-RT]
    ING -->|Conditional Put\nobservedAtEpochMs newer| DDB_S

    DDB_S -->|DynamoDB Stream| EVAL["risk_evaluator Lambda"]
    SCH2["EventBridge Schedule\nrate(1 minute) stale sweep"] --> EVAL
    EVAL -->|Query Reverse Index| DDB_W
    EVAL -->|PutEvents RiskChanged| BUS["Custom EventBridge Bus\nfogmode-bus"]

    BUS -->|Rule: RiskChanged| DISP["alert_dispatcher Lambda"]
    DISP -->|TransactWriteItems\natomic dedupe + row| DDB_A
    DISP -->|Publish + FilterPolicy\ntripId| SNS["SNS Topic\nfogmode-alerts"]
    SNS -->|Email| EMAIL[Traveller Inbox]

    EVAL -.->|OnFailure| DLQ[(SQS DLQ)]
    DISP -.->|OnFailure| DLQ
```

### Why Email Instead of SMS?
**Email is the primary SNS channel** because AWS SNS / End User Messaging SMS enforces:
1. **SMS Sandbox** on new accounts (max 10 verified phone numbers, 24h delete cool-down).
2. **India DLT registration** (TRAI rules): local alphabetic Sender ID routes only work through `ap-south-1` (Mumbai) or `ap-south-2` (Hyderabad) and require pre-registered Principal Entity ID, Content Template ID, and Sender Header.

Adding Slack, push, or SMS later means adding a new EventBridge rule or SNS subscriber—zero edits to `risk_evaluator` or `alert_dispatcher` (Open/Closed Principle).

---

## Quick Start (Zero AWS Required)

```bash
# 1. Create venv and install dev deps
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"

# 2. Run the interactive Fog Simulator locally
.venv/bin/python local_server.py
# Open http://127.0.0.1:8000

# 3. Verify everything (unit + Hypothesis property + moto AWS + E2E)
.venv/bin/ruff check src tests evaluation local_server.py
.venv/bin/mypy
.venv/bin/pytest -v

# 4. Reproduce benchmark numbers + SVG chart
.venv/bin/python -m evaluation.harness
.venv/bin/python -m evaluation.chart
```

---

## Project Map

| Path | What It Contains |
|---|---|
| [`DESIGN.md`](DESIGN.md) | Architecture, DynamoDB keys & access patterns, math derivation, 12 ADRs with rejected alternatives |
| [`DEMO.md`](DEMO.md) | Scripted 3-minute demo (false alarm avoided, early correct alert, cancellation) |
| [`DEPLOY.md`](DEPLOY.md) | Exact AWS SAM deploy commands, expected outputs, verified cost estimate, teardown |
| [`template.yaml`](template.yaml) | Readable AWS SAM IaC with least-privilege IAM per Lambda, Streams, EventBridge, SNS, SQS DLQ |
| [`src/fogmode/config.py`](src/fogmode/config.py) | Single file holding every tunable parameter and **why** it has that value |
| [`src/fogmode/core/`](src/fogmode/core/) | Pure Python engine (`probability.py`, `engine.py`, `alternatives.py`, `service.py`) — zero AWS imports |
| [`src/fogmode/ports/`](src/fogmode/ports/) | Narrow Protocols (DIP + ISP) for Feed, Repos, Events, Notifications |
| [`src/fogmode/adapters/`](src/fogmode/adapters/) | `SimulatedFeed`, optional `GtfsRtFeed`, `Memory*` fakes, and AWS `boto3` adapters |
| [`src/fogmode/handlers/`](src/fogmode/handlers/) | Four thin Lambda handlers (`trip_api`, `feed_ingest`, `risk_evaluator`, `alert_dispatcher`) |
| [`frontend/index.html`](frontend/index.html) | Self-contained Fog Simulator UI + SVG probability curve + demo presets |
| [`evaluation/`](evaluation/) | Benchmark harness, tuning sweep, SVG chart generator, and real `results.json` |
| [`learn/`](learn/) | From-zero teaching guide (AWS, math from scratch, code walkthrough, decision log, pitch kit) |
