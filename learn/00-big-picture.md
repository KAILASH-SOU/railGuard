# 00 — The Big Picture

Welcome! You already know Python, C++, and basic data structures (dicts/maps, queues, arrays). Everything in AWS and probability below builds directly on ideas you already know—no buzzword fog allowed.

## The Problem in Plain Words
Imagine you take two trains home: Train 1 from **Westgate → Central**, then walk across the station to catch Train 2 from **Central → Homeford**. You have a **12-minute** scheduled gap at Central.

Train 1 is running late. You want your phone to warn you *before* it's too late so you can prepare, walk faster, or pick the next train home.

## Why It's Actually Hard (The "Fog")
If train apps always knew exact arrival times to the second and walking always took exactly 5.0 minutes, this would be a 3-line `if` statement.

In real life, you are operating in **fog**:
1. **Patchy updates**: the train goes through a tunnel—no update for 8 minutes. Updates can arrive late, twice, or *out of order*.
2. **Variable platform change**: same-platform transfer takes ~2 min; different platform takes ~5.5 min; step-free with a lift takes ~8 min; and if the platform isn't announced yet, you don't even know which staircase to stand near!
3. **Timing matters**:
   - Alert too early on a tiny glitch → **boy who cried wolf** (false alarm; user turns off notifications).
   - Alert too late → you step off Train 1 and watch Train 2's taillights leave (useless).
   - Flip-flop (`AT_RISK → SAFE → AT_RISK → SAFE`) → maddening spam.

## The Whole Solution on One Page
Think of **Fog Mode** as a **calm, honest smart smoke detector** for your commute:

1. Instead of asking *"is delay > 5 minutes?"*, it computes the **probability** you miss the connection (`P(miss)`), using a bell curve (Normal distribution) whose **width grows** whenever updates stop coming or the platform is unknown.
2. It compares `P(miss)` against a **cost-based threshold** derived from *"how much worse is missing your train than checking one extra email?"* (here `R = 2.0` → alert threshold `33.3%`).
3. It protects your sanity with a **Schmitt trigger** (two different thresholds for turning ON vs turning OFF, plus requiring 2 consecutive checks before panicking)—unless the train is cancelled or `P(miss) ≥ 80%`, in which case it alerts **immediately**.
4. It runs a **1-minute timer** even when zero train updates arrive, so silence itself widens uncertainty and triggers a single *"live data lost"* heads-up after 8 minutes.
5. Whenever risk climbs above `SAFE`, it attaches the **earliest catchable replacement trains** (with platform and `+X min vs plan`) and a plain-language **"why"**.

## The Architecture in One Glance

```mermaid
flowchart LR
    U[You / Browser UI] -->|HTTPS| API["trip_api\n(Lambda)"]
    API --> T[(Trips DB)]
    API --> W[(TripWatch DB)]
    SCH1["1-min Clock\n(EventBridge)"] --> ING["feed_ingest\n(Lambda)"]
    ING -->|Newer only| S[(TrainStatus DB)]
    S -->|Change Stream| EVAL["risk_evaluator\n(Lambda)"]
    SCH2["1-min Clock\n(EventBridge)"] --> EVAL
    EVAL -->|Lookup watchers| W
    EVAL -->|RiskChanged event| BUS["Event Bus\n(EventBridge)"]
    BUS --> DISP["alert_dispatcher\n(Lambda)"]
    DISP -->|Once only| A[(Alerts DB)]
    DISP -->|Email| SNS["SNS Topic"]
    SNS --> EMAIL[Your Inbox]
```

**C++ analogy:** Imagine writing a pure `RiskEngine` library with zero OS imports (no sockets, no files). Around it sit 4 tiny `main()` adapters that wake up only when an HTTP request, a timer tick, a database write, or an event fires—do 20 milliseconds of work—and disappear.

## Reading Order
Read chapters `01` through `09` (one per tech), `10` (math from zero), `11` (every file explained), `12` (why every decision beat the alternatives), `13` (one trip traced end-to-end with real numbers), and `14` (pitch kit + 15 tough judge questions).
