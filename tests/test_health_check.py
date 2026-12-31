"""Tests for scripts/health_check.py and scripts/rollback.sh (dry-run)."""

import io
import json
import subprocess
import sys
import threading
import unittest
import urllib.error
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import health_check  # noqa: E402
from app.server import create_server  # noqa: E402


class FakeResponse:
    def __init__(self, status, payload):
        self._status = status
        self._body = json.dumps(payload).encode("utf-8")

    def getcode(self):
        return self._status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class CheckOnceTestCase(unittest.TestCase):
    def test_healthy_payload(self):
        opener = lambda req, timeout: FakeResponse(200, {"status": "ok", "version": "1.0.0"})
        healthy, detail = health_check.check_once("http://x/health", opener=opener)
        self.assertTrue(healthy)
        self.assertIn("1.0.0", detail)

    def test_degraded_payload_is_unhealthy(self):
        opener = lambda req, timeout: FakeResponse(200, {"status": "degraded"})
        healthy, _ = health_check.check_once("http://x/health", opener=opener)
        self.assertFalse(healthy)

    def test_http_503_is_unhealthy(self):
        def opener(req, timeout):
            raise urllib.error.HTTPError(
                req.full_url, 503, "Service Unavailable", hdrs=None,
                fp=io.BytesIO(b'{"status": "degraded"}'),
            )

        healthy, detail = health_check.check_once("http://x/health", opener=opener)
        self.assertFalse(healthy)
        self.assertIn("503", detail)

    def test_unreachable_is_unhealthy(self):
        def opener(req, timeout):
            raise urllib.error.URLError("connection refused")

        healthy, detail = health_check.check_once("http://x/health", opener=opener)
        self.assertFalse(healthy)
        self.assertIn("unreachable", detail)

    def test_non_json_is_unhealthy(self):
        class TextResponse(FakeResponse):
            def read(self):
                return b"not json"

        opener = lambda req, timeout: TextResponse(200, {})
        healthy, _ = health_check.check_once("http://x/health", opener=opener)
        self.assertFalse(healthy)


class WaitForHealthTestCase(unittest.TestCase):
    def test_retries_then_succeeds(self):
        attempts = {"n": 0}

        def opener(req, timeout):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise urllib.error.URLError("connection refused")
            return FakeResponse(200, {"status": "ok", "version": "1.0.0"})

        sleeps = []
        healthy = health_check.wait_for_health(
            "http://x/health", retries=5, interval=0.5, opener=opener,
            sleep=sleeps.append, log=lambda msg: None,
        )
        self.assertTrue(healthy)
        self.assertEqual(attempts["n"], 3)
        self.assertEqual(sleeps, [0.5, 0.5])  # no sleep after success

    def test_gives_up_after_retries(self):
        opener = lambda req, timeout: FakeResponse(200, {"status": "degraded"})
        healthy = health_check.wait_for_health(
            "http://x/health", retries=3, interval=0, opener=opener,
            sleep=lambda s: None, log=lambda msg: None,
        )
        self.assertFalse(healthy)

    def test_invalid_retries_rejected(self):
        with self.assertRaises(ValueError):
            health_check.wait_for_health("http://x/health", retries=0)


class HealthCheckCliTestCase(unittest.TestCase):
    """Exit codes against a real in-process server."""

    @classmethod
    def setUpClass(cls):
        cls.server = create_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "scripts" / "health_check.py"), *args],
            capture_output=True, text=True, timeout=30,
        )

    def test_exit_0_when_healthy(self):
        result = self.run_cli(
            "--url", f"http://127.0.0.1:{self.port}/health", "--retries", "3", "--interval", "0"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("OK:", result.stdout)

    def test_exit_1_when_unreachable(self):
        result = self.run_cli(
            "--url", "http://127.0.0.1:1/health", "--retries", "2", "--interval", "0",
            "--timeout", "0.5",
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("FAIL:", result.stdout)

    def test_exit_2_on_usage_error(self):
        result = self.run_cli("--retries", "0")
        self.assertEqual(result.returncode, 2)


class RollbackScriptTestCase(unittest.TestCase):
    def run_rollback(self, *args):
        return subprocess.run(
            ["bash", str(PROJECT_ROOT / "scripts" / "rollback.sh"), *args],
            capture_output=True, text=True, timeout=30, cwd=PROJECT_ROOT,
        )

    def test_dry_run_is_default_and_safe(self):
        result = self.run_rollback("v0.9.0")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("DRY RUN", result.stdout)
        self.assertIn("[dry-run] IMAGE_TAG=v0.9.0 docker compose up -d app", result.stdout)
        self.assertIn("No changes made", result.stdout)

    def test_missing_tag_is_usage_error(self):
        # Only meaningful when no .previous-image-tag file exists locally.
        if (PROJECT_ROOT / ".previous-image-tag").exists():
            self.skipTest(".previous-image-tag exists in this checkout")
        result = self.run_rollback()
        self.assertEqual(result.returncode, 2)

    def test_invalid_tag_rejected(self):
        result = self.run_rollback("bad;rm -rf /")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid image tag", result.stderr)


if __name__ == "__main__":
    unittest.main()
