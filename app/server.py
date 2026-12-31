"""Small standard-library web app used to demonstrate deployment and monitoring.

Endpoints:
    GET /         Human-readable status page (HTML)
    GET /health   JSON health report with simulated dependency checks
    GET /metrics  Prometheus text exposition format
    GET /version  JSON build/version information

Run locally:
    python3 -m app.server            # listens on 127.0.0.1:8000 by default
    PORT=9000 python3 -m app.server  # custom port

Simulate a failing dependency (for alert / rollback practice):
    HEALTH_SIMULATE_FAILURE=database python3 -m app.server
"""

from __future__ import annotations

import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from app import __version__
from app.metrics import Metrics

APP_NAME = "deployment-monitoring-platform"
KNOWN_PATHS = {"/", "/health", "/metrics", "/version"}


def dependency_checks(simulated_failure: str | None = None) -> dict[str, dict[str, str]]:
    """Return simulated dependency checks.

    No real database or cache is contacted: this project is self-contained
    and uses synthetic data only. Set HEALTH_SIMULATE_FAILURE to a check
    name (database, cache, or disk) to see a degraded /health response.
    """
    checks = {
        "database": {"status": "ok", "detail": "simulated connection pool healthy"},
        "cache": {"status": "ok", "detail": "simulated cache reachable"},
        "disk": {"status": "ok", "detail": "simulated disk usage below threshold"},
    }
    if simulated_failure in checks:
        checks[simulated_failure] = {
            "status": "error",
            "detail": "simulated failure injected via HEALTH_SIMULATE_FAILURE",
        }
    return checks


def health_payload(metrics: Metrics, simulated_failure: str | None = None) -> tuple[int, dict]:
    """Build the /health payload and HTTP status code."""
    checks = dependency_checks(simulated_failure)
    healthy = all(check["status"] == "ok" for check in checks.values())
    payload = {
        "status": "ok" if healthy else "degraded",
        "app": APP_NAME,
        "version": os.environ.get("APP_VERSION", __version__),
        "uptime_seconds": round(metrics.uptime_seconds(), 3),
        "checks": checks,
    }
    return (200 if healthy else 503), payload


def version_payload() -> dict:
    return {
        "app": APP_NAME,
        "version": os.environ.get("APP_VERSION", __version__),
        "git_sha": os.environ.get("GIT_SHA", "unknown"),
        "environment": os.environ.get("APP_ENV", "local"),
    }


def make_handler(metrics: Metrics):
    """Create a request handler class bound to one Metrics instance."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "DeploymentDemo/1.0"
        # Quieter logs: one structured-ish line per request to stdout.
        def log_message(self, format, *args):  # noqa: A002 - stdlib signature
            print(f"{self.address_string()} - {format % args}", flush=True)

        def do_GET(self):  # noqa: N802 - stdlib naming
            started = time.monotonic()
            path = urlparse(self.path).path
            # Normalise unknown paths so metric label cardinality stays bounded.
            metric_path = path if path in KNOWN_PATHS else "/not-found"
            status = 500
            try:
                if path == "/":
                    status = self._send_html()
                elif path == "/health":
                    status, payload = health_payload(
                        metrics, os.environ.get("HEALTH_SIMULATE_FAILURE")
                    )
                    self._send_json(status, payload)
                elif path == "/metrics":
                    status = 200
                    self._send(
                        status,
                        metrics.render().encode("utf-8"),
                        "text/plain; version=0.0.4; charset=utf-8",
                    )
                elif path == "/version":
                    status = 200
                    self._send_json(status, version_payload())
                else:
                    status = 404
                    self._send_json(status, {"error": "not found", "path": path})
            finally:
                metrics.record("GET", metric_path, status, time.monotonic() - started)

        def do_POST(self):  # noqa: N802 - stdlib naming
            started = time.monotonic()
            status = 405
            try:
                self._send_json(status, {"error": "method not allowed"})
            finally:
                metrics.record("POST", "/not-found", status, time.monotonic() - started)

        def _send_html(self) -> int:
            body = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{APP_NAME}</title></head>
<body>
  <h1>{APP_NAME}</h1>
  <p>Status: running. Version {version_payload()['version']}.</p>
  <ul>
    <li><a href="/health">/health</a> - JSON health and dependency checks</li>
    <li><a href="/metrics">/metrics</a> - Prometheus metrics</li>
    <li><a href="/version">/version</a> - build information</li>
  </ul>
</body>
</html>
""".encode("utf-8")
            self._send(200, body, "text/html; charset=utf-8")
            return 200

        def _send_json(self, status: int, payload: dict) -> None:
            self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def create_server(host: str = "127.0.0.1", port: int = 8000, metrics: Metrics | None = None):
    """Create (but do not start) the HTTP server. Tests use port=0 (ephemeral)."""
    metrics = metrics if metrics is not None else Metrics()
    server = ThreadingHTTPServer((host, port), make_handler(metrics))
    server.metrics = metrics  # type: ignore[attr-defined]
    return server


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = create_server(host, port)
    print(f"{APP_NAME} {version_payload()['version']} listening on {host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Shutting down.", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
