"""Unit tests for the Prometheus metrics registry."""

import re
import unittest

from app.metrics import LATENCY_BUCKETS, Metrics


class MetricsTestCase(unittest.TestCase):
    def test_empty_metrics_render_valid_exposition(self):
        body = Metrics().render()
        self.assertIn("http_request_errors_total 0", body)
        self.assertIn('http_request_duration_seconds_bucket{le="+Inf"} 0', body)
        self.assertIn("http_request_duration_seconds_count 0", body)
        self.assertRegex(body, r"app_uptime_seconds \d+\.\d+")

    def test_counts_errors_and_histogram(self):
        metrics = Metrics()
        metrics.record("GET", "/", 200, 0.004)
        metrics.record("GET", "/", 200, 0.2)
        metrics.record("GET", "/not-found", 404, 0.001)
        metrics.record("POST", "/not-found", 500, 3.0)

        self.assertEqual(metrics.request_count, 4)
        self.assertEqual(metrics.error_count, 2)

        body = metrics.render()
        self.assertIn('http_requests_total{method="GET",path="/",status="200"} 2', body)
        self.assertIn('http_requests_total{method="GET",path="/not-found",status="404"} 1', body)
        self.assertIn("http_request_errors_total 2", body)
        self.assertIn("http_request_duration_seconds_count 4", body)
        # Buckets are cumulative: le=0.005 covers the 0.004 and 0.001 samples.
        self.assertIn('http_request_duration_seconds_bucket{le="0.005"} 2', body)
        self.assertIn('http_request_duration_seconds_bucket{le="+Inf"} 4', body)

    def test_histogram_buckets_are_monotonic(self):
        metrics = Metrics()
        for duration in (0.001, 0.03, 0.4, 2.0, 30.0):
            metrics.record("GET", "/", 200, duration)
        body = metrics.render()
        counts = [
            int(m.group(1))
            for m in re.finditer(r'http_request_duration_seconds_bucket\{le="[^"]+"\} (\d+)', body)
        ]
        self.assertEqual(len(counts), len(LATENCY_BUCKETS) + 1)  # +1 for +Inf
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(counts[-1], 5)

    def test_label_escaping(self):
        metrics = Metrics()
        metrics.record("GET", '/weird"path', 200, 0.001)
        self.assertIn(r'path="/weird\"path"', metrics.render())


if __name__ == "__main__":
    unittest.main()
