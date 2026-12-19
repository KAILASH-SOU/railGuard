"""Pure-Python SVG bar chart generator from `evaluation/results.json`.

No matplotlib dependency required—keeps CI instant and renders crisply on GitHub.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def generate_svg(results: dict[str, Any]) -> str:
    policies = results["policies"]
    short_labels = ["Fog Mode", "Delay > 5 min", "Only Impossible"]
    colors = ["#0ea5e9", "#f59e0b", "#ef4444"]

    width, height = 860, 340
    panels = [
        ("False-Alarm Rate (lower better)", "false_alarm_rate", 100.0, "%"),
        ("Missed-Alert Rate (lower better)", "missed_alert_rate", 100.0, "%"),
        ("Median Lead Time (higher better)", "median_lead_time_min", 1.0, "m"),
    ]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="Fog Mode evaluation comparison">',
        '  <rect width="100%" height="100%" rx="12" fill="#0f172a"/>',
        f'  <text x="28" y="34" fill="#f8fafc" font-family="system-ui,-apple-system,sans-serif" font-size="18" font-weight="700">Fog Mode vs Naive Baselines ({results["num_trips"]:,} Simulated Patchy-Feed Trips)</text>',
        '  <text x="28" y="54" fill="#94a3b8" font-family="system-ui,-apple-system,sans-serif" font-size="12">Seed '
        + str(results["seed"])
        + f' • Cost ratio R={results["config"]["cost_ratio_miss_to_false"]} • AT_RISK threshold={results["config"]["at_risk_threshold"]*100:.1f}% • Debounce={results["config"]["debounce_confirm_count"]}</text>',
    ]

    panel_w = 248
    gap = 28
    start_x = 28
    chart_top = 98
    chart_h = 165

    for p_idx, (title, key, scale, unit) in enumerate(panels):
        px = start_x + p_idx * (panel_w + gap)
        raw_vals = [float(p[key]) * scale for p in policies]
        max_val = max(max(raw_vals), 1.0) * 1.18

        lines.append(
            f'  <rect x="{px}" y="72" width="{panel_w}" height="220" rx="8" fill="#1e293b" stroke="#334155" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{px + 12}" y="94" fill="#e2e8f0" font-family="system-ui,-apple-system,sans-serif" font-size="12" font-weight="600">{title}</text>'
        )

        # Baseline axis
        base_y = chart_top + chart_h
        lines.append(
            f'  <line x1="{px + 16}" y1="{base_y}" x2="{px + panel_w - 16}" y2="{base_y}" stroke="#475569" stroke-width="1"/>'
        )

        bar_w = 50
        bar_gap = 22
        bars_start = px + 26
        for i, val in enumerate(raw_vals):
            bh = max(2.0, (val / max_val) * (chart_h - 32))
            bx = bars_start + i * (bar_w + bar_gap)
            by = base_y - bh
            lines.append(
                f'  <rect x="{bx}" y="{by:.1f}" width="{bar_w}" height="{bh:.1f}" rx="4" fill="{colors[i]}"/>'
            )
            lines.append(
                f'  <text x="{bx + bar_w/2:.1f}" y="{by - 6:.1f}" text-anchor="middle" fill="#f8fafc" font-family="system-ui,-apple-system,sans-serif" font-size="12" font-weight="700">{val:.1f}{unit}</text>'
            )
            label = short_labels[i] if i < len(short_labels) else str(i)
            lines.append(
                f'  <text x="{bx + bar_w/2:.1f}" y="{base_y + 18}" text-anchor="middle" fill="#cbd5e1" font-family="system-ui,-apple-system,sans-serif" font-size="10">{label}</text>'
            )

    # Legend footer
    ly = 318
    lx = 28
    for i, label in enumerate(short_labels):
        lines.append(f'  <rect x="{lx}" y="{ly - 10}" width="12" height="12" rx="3" fill="{colors[i]}"/>')
        lines.append(
            f'  <text x="{lx + 18}" y="{ly}" fill="#cbd5e1" font-family="system-ui,-apple-system,sans-serif" font-size="12">{label}</text>'
        )
        lx += 160

    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    res_path = root / "evaluation" / "results.json"
    out_path = root / "docs" / "eval_comparison.svg"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(res_path.read_text(encoding="utf-8"))
    out_path.write_text(generate_svg(data), encoding="utf-8")
    print(f"Wrote chart to {out_path}")


if __name__ == "__main__":
    main()
