# 10 — Math from Zero (No Stats PhD Needed)

You know Python, C++, and basic algebra. That is *everything* you need to derive Fog Mode's entire probability engine from scratch!

---

## 1. The Normal Distribution (Bell Curve)
Suppose your friend says *"I'll be there in 5.5 minutes."* They don't mean `5.500000` minutes on the dot—they might arrive in `4.0` min (empty stairs) or `7.0` min (slow crowd).

A **Normal distribution** $\mathcal{N}(\mu, \sigma^2)$ describes a fuzzy number with two dials:
- **Mean ($\mu$)**: the center / best guess (`5.5` min).
- **Standard deviation ($\sigma$)**: the fuzziness / spread (`1.5` min).
  - ~68% of the time, the real value lands within $\mu \pm 1\sigma$ (`4.0` to `7.0` min).
  - ~95% of the time, within $\mu \pm 2\sigma$ (`2.5` to `8.5` min).
- **Variance ($\sigma^2$)**: just $\sigma$ squared (`1.5² = 2.25`). We keep things squared while combining them!

---

## 2. The CDF $\Phi(z)$ — Turning a Bell Curve into a Percentage
Ask: *"What fraction of the bell curve lies to the LEFT of some number $z$?"*
That's the **Cumulative Distribution Function** (CDF), written $\Phi(z)$ for the standard bell curve $\mathcal{N}(0, 1)$:
- $\Phi(0) = 0.50$ (exactly half the curve is below 0).
- $\Phi(-1) \approx 0.159$ (about 16% is more than 1 SD below the mean).
- $\Phi(+1) \approx 0.841$ (about 84% is below +1 SD).
- $\Phi(-2) \approx 0.023$ (only ~2.3% is more than 2 SD below the mean).

In Python stdlib (zero `scipy` or `numpy`!):
```python
def normal_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
```
`math.erf` (error function) is built straight into Python's C math library and gives ~15 digits of precision in nanoseconds.

---

## 3. Why Variances ADD (Even When You Subtract!)
This is the single coolest intuition in probability.

Suppose **two** random wobbles affect you:
- Train 1 arrives at `A1 = 30 ± 3 min` ($\sigma_1 = 3$, variance $3^2 = 9$).
- Walking takes `T = 5 ± 4 min` ($\sigma_T = 4$, variance $4^2 = 16$).

What is the uncertainty of **spare time** `S = D2 - (A1 + T)`?
**Beginner trap:** *"Since we subtract `A1` from `D2`, maybe the uncertainties cancel out?"*
**Reality:** NO! Sometimes Train 1 is late *and* the lift is slow at the same time—errors stack **wider**, never narrower (think of error bars in physics lab, or the Pythagorean theorem!).

For **independent** random variables:
$$\operatorname{Var}(D_2 - A_1 - T) = \operatorname{Var}(D_2) + \operatorname{Var}(A_1) + \operatorname{Var}(T)$$
So:
$$\sigma_S = \sqrt{\sigma_1^2 + \sigma_T^2 + \sigma_2^2}$$
Using our example above: $\sqrt{9 + 16} = \sqrt{25} = 5$ (not `3 + 4 = 7`, because bad luck doesn't *always* happen on both legs simultaneously!).

### Why Staleness Uses $\sqrt{\text{minutes stale}}$
In a tunnel with no GPS updates, the train can drift slightly earlier or later each minute—a **random walk** (like a drunk person flipping a coin each minute to step +1 or −1).
After $k$ minutes, the variance adds $k$ times ($\text{rate}^2 \cdot k$), so the **standard deviation grows as $\sqrt{k}$**!
- 1 min stale → small uncertainty.
- 4 min stale → 2× the staleness spread.
- 16 min stale → 4× the staleness spread.
(Capped at `max_stale_minutes_for_growth = 45.0` so variance never blows up to infinity.)

---

## 4. Deriving $P(\text{miss})$ Step by Step

1. Define **slack** (spare minutes before Train 2 leaves):
   $$S = D_2 - (A_1 + T)$$
2. You **miss** the connection whenever $S < 0$ (you arrive at Train 2's platform after it left).
3. Because $A_1, T, D_2$ are modeled as independent normals, their linear combination $S$ is also normal:
   $$S \sim \mathcal{N}(\mu_S, \sigma_S^2)$$
   with:
   $$\mu_S = \mu_{D2} - (\mu_{A1} + \mu_T), \qquad \sigma_S = \sqrt{\sigma_{A1}^2 + \sigma_T^2 + \sigma_{D2}^2}$$
4. Convert to a standard normal $Z = \frac{S - \mu_S}{\sigma_S} \sim \mathcal{N}(0, 1)$:
   $$P(\text{miss}) = P(S < 0) = P\!\left(\frac{S - \mu_S}{\sigma_S} < \frac{0 - \mu_S}{\sigma_S}\right) = \Phi\!\left(-\frac{\mu_S}{\sigma_S}\right)$$

That's it. Literally 1 line of code in [`src/fogmode/core/probability.py`](../src/fogmode/core/probability.py)!

---

## 5. Worked Numeric Example (Check It With a Calculator!)
Take our demo trip:
- Scheduled gap `D2 - A1` = `12.0` min (`18:42 - 18:30`).
- **Leg 1** (`EX101`): delay `+6.5` min, `3` stops left, `2.0` min stale, **platform NOT announced**.
- **Leg 2** (`BR202`): delay `0.0` min, `2` stops left, `0.0` min stale.
- Profile: `different_platform` + `normal` pace (`mean = 5.5`, `sd = 1.5`).

Step by step:
1. **Leg 1 SD**:
   $$\sigma_{A1} = \sqrt{0.8^2 + 0.75^2 \cdot 3 + 0.85^2 \cdot 2} = \sqrt{0.64 + 1.6875 + 1.445} = \sqrt{3.7725} \approx 1.94\text{ min}$$
2. **Leg 2 SD**:
   $$\sigma_{D2} = \sqrt{0.6^2 + 0.45^2 \cdot 2 + 0.55^2 \cdot 0} = \sqrt{0.36 + 0.405} = \sqrt{0.765} \approx 0.87\text{ min}$$
3. **Transfer (platform unannounced adds +2.0 mean, +1.6 SD)**:
   $$\mu_T = 5.5 + 2.0 = 7.5\text{ min}, \qquad \sigma_T = \sqrt{1.5^2 + 1.6^2} = \sqrt{2.25 + 2.56} = \sqrt{4.81} \approx 2.19\text{ min}$$
4. **Combine slack**:
   $$\mu_S = (12.0 + 0.0) - (6.5 + 7.5) = -2.0\text{ min}$$
   $$\sigma_S = \sqrt{3.7725 + 4.81 + 0.765} = \sqrt{9.3475} \approx 3.06\text{ min}$$
5. **Miss probability**:
   $$z = -\frac{-2.0}{3.06} = +0.654 \implies P(\text{miss}) = \Phi(+0.654) \approx \mathbf{74.3\%}!$$

Now see what happens if the **platform IS announced** (`-2.0` min mean, no `+1.6` SD penalty) and delay is only `5.5` min, fresh (`0` min stale), `2` stops left:
- $\mu_S = 12.0 - (5.5 + 5.5) = +1.0$ min (positive!)
- $\sigma_S \approx 2.15$ min
- $z = -1.0 / 2.15 \approx -0.465 \implies P(\text{miss}) \approx 32.1\%$ — **below** our `33.3%` `AT_RISK` threshold!

A naive `delay > 5 min` rule panicked at `5.5` min. Fog Mode said *"chill—you still have positive slack!"*

---

## 6. How Cost Ratios Become Alert Thresholds (Bayes Rule)
Suppose:
- **Cost of a false alarm** = $C_{\text{false}} = 1$ (checking an extra email, mildly annoying).
- **Cost of a silent missed train** = $C_{\text{miss}} = R$ (waiting 35 min on a cold platform, maybe a taxi).

Ask: *When is sending an alert cheaper on average than staying quiet?*
- Expected pain of staying **silent**: $p \cdot C_{\text{miss}} = p \cdot R$
- Expected pain of **alerting**: $(1 - p) \cdot C_{\text{false}} = 1 - p$

Alert when silence hurts more:
$$p \cdot R > 1 - p \implies p(R + 1) > 1 \implies p > \frac{1}{1 + R}$$

Look how intuitive the numbers are:
- $R = 1$ (equal pain) → alert at $p > 50\%$.
- **$R = 2.0$** (our tuned default!) → alert at $p > \frac{1}{3} = \mathbf{33.3\%}$.
- $R = 4.0$ (last train of the night!) → alert at $p > \frac{1}{5} = \mathbf{20.0\%}$.

## 7. The Schmitt Trigger Analogy (Electronics!)
Think of your home thermostat set to `22°C`:
- If it turned the AC **ON** at `22.0°C` and **OFF** at `21.99°C`, the compressor would click ON/OFF 50 times a minute and burn out.
- Instead, it turns ON at `22.5°C` and waits until `21.5°C` to turn OFF. That gap is called **hysteresis** (in electronics, a **Schmitt trigger**).

Fog Mode does the exact same thing:
- Enter `AT_RISK` at **`33.3%`** (after 2 consecutive fresh hits, *or* immediately if cancelled / `≥ 80%` / urgent window).
- Stay `AT_RISK` until risk drops strictly below **`20.0%`** (`33.3% × 0.60`).
Result in our 4,000-trip benchmark: flapping dropped from **34.5%** (`delay > 5 min`) down to **16.1%**!
