"""Zero-AWS local dev server running the exact same handlers as AWS Lambda.

Usage:
    python local_server.py
Then open http://127.0.0.1:8000 in your browser.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

# Ensure `src` is importable even if run without editable install.
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fogmode.adapters.memory_store import (  # noqa: E402
    MemoryAlertRepo,
    MemoryNotificationPublisher,
    MemoryTrainStatusRepo,
    MemoryTripRepo,
    MemoryTripWatchRepo,
)
from fogmode.adapters.simulated_feed import SimulatedFeed  # noqa: E402
from fogmode.domain.models import RiskChangedEvent  # noqa: E402
from fogmode.handlers.alert_dispatcher import handle_dispatch  # noqa: E402
from fogmode.handlers.trip_api import ApiDependencies, handle_http_request  # noqa: E402
from fogmode.serialization import risk_event_to_dict  # noqa: E402


class _LocalEventBus:
    """Mimics EventBridge routing RiskChanged events straight to alert_dispatcher."""

    def __init__(self, alert_repo: MemoryAlertRepo, notifier: MemoryNotificationPublisher) -> None:
        self._alert_repo = alert_repo
        self._notifier = notifier

    def publish_risk_changed(self, event: RiskChangedEvent) -> None:
        handle_dispatch(
            {"detail": risk_event_to_dict(event)},
            self._alert_repo,
            self._notifier,
        )


def _build_deps() -> ApiDependencies:
    trip_repo = MemoryTripRepo()
    status_repo = MemoryTrainStatusRepo()
    watch_repo = MemoryTripWatchRepo()
    alert_repo = MemoryAlertRepo()
    notifier = MemoryNotificationPublisher()
    bus = _LocalEventBus(alert_repo, notifier)
    feed = SimulatedFeed(seed=42)
    return ApiDependencies(
        trip_repo=trip_repo,
        status_repo=status_repo,
        watch_repo=watch_repo,
        alert_repo=alert_repo,
        feed=feed,
        event_publisher=bus,
        notifier=notifier,
    )


DEPS = _build_deps()


class FogModeHandler(BaseHTTPRequestHandler):
    def _dispatch(self, method: str) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else ""
        event: dict[str, Any] = {
            "requestContext": {"http": {"method": method, "path": self.path.split("?", 1)[0]}},
            "body": raw_body,
        }
        resp = handle_http_request(event, DEPS, now=datetime.now(UTC))
        status = int(resp["statusCode"])
        body_bytes = str(resp["body"]).encode("utf-8")
        self.send_response(status)
        for k, v in resp.get("headers", {}).items():
            self.send_header(k, str(v))
        self.send_header("Content-Length", str(len(body_bytes)))
        self.end_headers()
        self.wfile.write(body_bytes)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[fogmode-local] {format % args}")


def main() -> None:
    port = 8000
    server = HTTPServer(("127.0.0.1", port), FogModeHandler)
    print(f"Fog Mode local simulator running at http://127.0.0.1:{port}")
    print(f"Thresholds: {json.dumps({'at_risk': round(DEPS.config.at_risk_threshold, 3), 'exit': round(DEPS.config.at_risk_exit_threshold, 3), 'watch': DEPS.config.watch_threshold})}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local server.")
        server.server_close()


if __name__ == "__main__":
    main()
