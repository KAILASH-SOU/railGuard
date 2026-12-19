"""Structured JSON logging and CloudWatch Embedded Metric Format (EMF) helpers.

Using stdout JSON + EMF emits custom CloudWatch metrics at zero extra API-call
latency inside Lambda (no `cloudwatch:PutMetricData` IAM permission required).
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any


def log_json(event: str, level: str = "INFO", **fields: Any) -> None:
    """Emit a single-line structured JSON log entry to stdout."""
    payload: dict[str, Any] = {
        "ts": int(time.time() * 1000),
        "level": level,
        "event": event,
        **fields,
    }
    sys.stdout.write(json.dumps(payload, default=str) + "\n")


def emit_metric(
    name: str,
    value: float,
    unit: str = "Count",
    service: str = "fogmode",
    namespace: str = "FogMode",
) -> None:
    """Emit a CloudWatch EMF metric line to stdout."""
    emf: dict[str, Any] = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": namespace,
                    "Dimensions": [["Service"]],
                    "Metrics": [{"Name": name, "Unit": unit}],
                }
            ],
        },
        "Service": service,
        name: value,
    }
    sys.stdout.write(json.dumps(emf) + "\n")
