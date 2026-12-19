# Scripted 3-Minute Live Demo — Fog Mode

Start the zero-AWS local simulator (or open the deployed `TripApiUrl` from `sam deploy`):

```bash
python local_server.py
# Open http://127.0.0.1:8000
```

---

## 0:00 – 0:30 | Hook & The Hard Part
> "Everyone builds a train app that screams when delay > 5 minutes. When feeds are patchy and changing platforms takes anywhere from 3 to 11 minutes, fixed thresholds spam travellers with false alarms or stay silent until it's too late. **Fog Mode** models uncertainty directly as a probability distribution on AWS EventBridge, Lambda, DynamoDB Streams, and SNS."

Point at the top bar: `Bayes R=2.0 • AT_RISK ≥ 33.3% • Exit < 20.0%`.

## 0:30 – 1:15 | Act 1: False Alarm Avoided (Debounce + Uncertainty)
1. Click **"1. False Alarm Avoided"**.
2. Point at the slider (`5.5 min` delay — **above** a naive `> 5 min` rule!).
3. Show the **Miss-Probability Curve** and the **Why box**:
   - Platform is announced, update is fresh, `mean slack` is still positive.
   - Naive `delay > 5 min` already panicked.
   - Fog Mode holds steady at `WATCH` (soft heads-up) because a single spike does not pass the Schmitt-trigger debounce!
   - *Key takeaway*: zero frantic email on a noisy blip.

## 1:15 – 2:15 | Act 2: Early Correct Alert (Growing Fog + Unannounced Platform)
1. Click **"2. Early Alert"**.
2. Explain what just happened: two consecutive updates with `6.5 → 7.5 min` delay AND **unannounced platform** (+2.0 min mean, +1.6 min SD).
3. Watch the **Level badge** jump to `AT_RISK` and the **Alert Log** record **one** idempotent alert.
4. Read the **"What would change this"** line aloud, then point at **Next Catchable Services** (earliest departures clearing the transfer mean + safety margin, with platform & `+X min vs plan`).
5. *Bonus live move*: drag **Update Staleness** from `1 min` to `15 min` and watch the `±1σ` uncertainty widen automatically even with **zero** new delay!

## 2:15 – 2:50 | Act 3: Instant Cancellation & Evidence
1. Click **"3. Cancellation"**.
2. Debounce is bypassed immediately → `BROKEN` (`100%` miss chance) with replacement services listed.
3. Show the benchmark chart in `README.md` (`docs/eval_comparison.svg`): 4,000 simulated patchy-feed trips proving lower expected cost, dramatically fewer missed alerts, and less flapping than both naive baselines.

## 2:50 – 3:00 | Close
> "Pure Python core, zero AWS imports, 100% tested with pytest, Hypothesis, and moto, deployed with one `sam deploy` for pennies a month."
