"""Sensitivity sweep over cost_ratio and debounce_confirm_count to justify defaults."""

from __future__ import annotations

from dataclasses import replace

from evaluation.harness import (
    eval_fog_mode,
    eval_naive_fixed_delay,
    eval_naive_impossible,
    generate_scenarios,
)
from fogmode.config import DEFAULT_CONFIG


def main() -> None:
    scenarios = generate_scenarios(num_trips=2000, seed=2026, config=DEFAULT_CONFIG)
    print("Fixed baselines (evaluated at R=2.8 reference cost):")
    for base in (eval_naive_fixed_delay(scenarios), eval_naive_impossible(scenarios)):
        print(
            f"  {base.name:<42} FAR={base.false_alarm_rate*100:5.1f}% "
            f"MAR={base.missed_alert_rate*100:5.1f}% Lead={base.median_lead_time_min:4.1f}m "
            f"Flap={base.flapping_rate*100:4.1f}% Cost={base.expected_cost_per_trip:.4f}"
        )

    print("\nFog Mode sweep (cost_ratio R, debounce):")
    for ratio in (2.0, 2.5, 2.8, 3.5, 4.0):
        for debounce in (1, 2):
            cfg = replace(
                DEFAULT_CONFIG,
                cost_ratio_miss_to_false=ratio,
                debounce_confirm_count=debounce,
            )
            m = eval_fog_mode(scenarios, cfg)
            print(
                f"  R={ratio:.1f} (p*={cfg.at_risk_threshold:.3f}) deb={debounce}: "
                f"FAR={m.false_alarm_rate*100:5.1f}% MAR={m.missed_alert_rate*100:5.1f}% "
                f"Lead={m.median_lead_time_min:4.1f}m Flap={m.flapping_rate*100:4.1f}% "
                f"OwnCost={m.expected_cost_per_trip:.4f}"
            )


if __name__ == "__main__":
    main()
