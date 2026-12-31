"""Thread-safe in-process metrics rendered in Prometheus text format.

Only the Python standard library is used. This is intentionally small:
it shows how counters, a histogram, and gauges work without hiding the
mechanics behind a client library.
"""

from __future__ import annotations

import threading
import time
from collections import Counter, defaultdict

# Histogram bucket upper bounds in seconds (Prometheus "le" labels).
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Metrics:
    """Collect request metrics and render them for Prometheus scraping."""

    def __init__(self, start_time: float | None = None) -> None:
        self._lock = threading.Lock()
        self._start_time = time.monotonic() if start_time is None else start_time
        self._requests: Counter[tuple[str, str, str]] = Counter()
        self._errors = 0
        self._bucket_counts: dict[float, int] = defaultdict(int)
        self._latency_sum = 0.0
        self._latency_count = 0

    def record(self, method: str, path: str, status: int, duration_seconds: float) -> None:
        """Record one completed HTTP request."""
        with self._lock:
            self._requests[(method, path, str(status))] += 1
            if status >= 400:
                self._errors += 1
            for bucket in LATENCY_BUCKETS:
                if duration_seconds <= bucket:
                    self._bucket_counts[bucket] += 1
            self._latency_sum += duration_seconds
            self._latency_count += 1

    @property
    def error_count(self) -> int:
        with self._lock:
            return self._errors

    @property
    def request_count(self) -> int:
        with self._lock:
            return sum(self._requests.values())

    def uptime_seconds(self) -> float:
        return max(0.0, time.monotonic() - self._start_time)

    def render(self) -> str:
        """Return metrics in Prometheus text exposition format (version 0.0.4)."""
        with self._lock:
            requests = dict(self._requests)
            errors = self._errors
            buckets = dict(self._bucket_counts)
            latency_sum = self._latency_sum
            latency_count = self._latency_count

        lines: list[str] = [
            "# HELP http_requests_total Total HTTP requests by method, path and status.",
            "# TYPE http_requests_total counter",
        ]
        for (method, path, status), count in sorted(requests.items()):
            lines.append(
                'http_requests_total{method="%s",path="%s",status="%s"} %d'
                % (_escape_label(method), _escape_label(path), _escape_label(status), count)
            )

        lines += [
            "# HELP http_request_errors_total Total HTTP responses with status >= 400.",
            "# TYPE http_request_errors_total counter",
            f"http_request_errors_total {errors}",
            "# HELP http_request_duration_seconds HTTP request latency in seconds.",
            "# TYPE http_request_duration_seconds histogram",
        ]
        for bucket in LATENCY_BUCKETS:
            lines.append(
                f'http_request_duration_seconds_bucket{{le="{bucket:g}"}} {buckets.get(bucket, 0)}'
            )
        lines.append(f'http_request_duration_seconds_bucket{{le="+Inf"}} {latency_count}')
        lines.append(f"http_request_duration_seconds_sum {latency_sum:.6f}")
        lines.append(f"http_request_duration_seconds_count {latency_count}")
        lines += [
            "# HELP app_uptime_seconds Seconds since the application process started.",
            "# TYPE app_uptime_seconds gauge",
            f"app_uptime_seconds {self.uptime_seconds():.3f}",
            "# HELP app_up Whether the application process is serving requests (1 = up).",
            "# TYPE app_up gauge",
            "app_up 1",
            "",
        ]
        return "\n".join(lines)
