"""Endpoint tests against an in-process server on an ephemeral port."""

import json
import os
import threading
import unittest
import urllib.error
import urllib.request

from app.metrics import Metrics
from app.server import create_server, dependency_checks, health_payload


class AppTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metrics = Metrics()
        cls.server = create_server("127.0.0.1", 0, metrics=cls.metrics)  # port 0 = ephemeral
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
            return resp.status, resp.headers.get_content_type(), resp.read().decode("utf-8")

    def test_root_page(self):
        status, content_type, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "text/html")
        self.assertIn("/health", body)
        self.assertIn("/metrics", body)

    def test_health_ok(self):
        status, content_type, body = self.get("/health")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "application/json")
        payload = json.loads(body)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["app"], "deployment-monitoring-platform")
        self.assertIn("version", payload)
        self.assertGreaterEqual(payload["uptime_seconds"], 0)
        for check in ("database", "cache", "disk"):
            self.assertEqual(payload["checks"][check]["status"], "ok")

    def test_version(self):
        status, _, body = self.get("/version")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["app"], "deployment-monitoring-platform")
        self.assertTrue(payload["version"])
        self.assertIn("git_sha", payload)
        self.assertIn("environment", payload)

    def test_unknown_path_is_404_json(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/does-not-exist")
        self.assertEqual(ctx.exception.code, 404)
        payload = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertEqual(payload["error"], "not found")

    def test_metrics_format_after_traffic(self):
        self.get("/")
        self.get("/health")
        status, content_type, body = self.get("/metrics")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "text/plain")
        # Prometheus exposition format essentials.
        self.assertIn("# HELP http_requests_total", body)
        self.assertIn("# TYPE http_requests_total counter", body)
        self.assertIn('http_requests_total{method="GET",path="/",status="200"}', body)
        self.assertIn("# TYPE http_request_errors_total counter", body)
        self.assertIn("# TYPE http_request_duration_seconds histogram", body)
        self.assertIn('http_request_duration_seconds_bucket{le="+Inf"}', body)
        self.assertIn("http_request_duration_seconds_sum", body)
        self.assertIn("http_request_duration_seconds_count", body)
        self.assertIn("# TYPE app_uptime_seconds gauge", body)
        self.assertIn("app_up 1", body)

    def test_error_count_increments_on_404(self):
        before = self.metrics.error_count
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/missing-again")
        self.assertEqual(self.metrics.error_count, before + 1)


class HealthLogicTestCase(unittest.TestCase):
    def test_simulated_failure_makes_health_degraded_503(self):
        status, payload = health_payload(Metrics(), simulated_failure="database")
        self.assertEqual(status, 503)
        self.assertEqual(payload["status"], "degraded")
        self.assertEqual(payload["checks"]["database"]["status"], "error")
        self.assertEqual(payload["checks"]["cache"]["status"], "ok")

    def test_unknown_simulated_failure_is_ignored(self):
        checks = dependency_checks("not-a-check")
        self.assertTrue(all(c["status"] == "ok" for c in checks.values()))

    def test_health_env_var_end_to_end(self):
        os.environ["HEALTH_SIMULATE_FAILURE"] = "cache"
        try:
            server = create_server("127.0.0.1", 0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5)
                self.assertEqual(ctx.exception.code, 503)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
        finally:
            del os.environ["HEALTH_SIMULATE_FAILURE"]


if __name__ == "__main__":
    unittest.main()
