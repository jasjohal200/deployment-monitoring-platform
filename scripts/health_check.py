#!/usr/bin/env python3
"""Poll a /health endpoint until it reports healthy, with retries.

Usage:
    python3 scripts/health_check.py [--url URL] [--retries N]
                                    [--interval SECONDS] [--timeout SECONDS]

Exit codes:
    0  Healthy (HTTP 200 and JSON status == "ok")
    1  Unhealthy after all retries (bad status, bad payload, or unreachable)
    2  Usage error (invalid arguments)

The URL defaults to $HEALTH_URL or http://localhost:8000/health.
Standard library only, so it can run inside the slim app image as a
container healthcheck or from CI after a deploy.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable

DEFAULT_URL = "http://localhost:8000/health"


def check_once(url: str, timeout: float = 2.0, opener=None) -> tuple[bool, str]:
    """Perform one health check. Returns (healthy, human-readable detail)."""
    open_fn = opener if opener is not None else urllib.request.urlopen
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with open_fn(request, timeout=timeout) as response:
            status = response.getcode()
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        # A 503 from /health means "degraded", which is a valid answer.
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:  # pragma: no cover - defensive
            body = ""
        return False, f"HTTP {exc.code}: {body[:200]}"
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return False, f"unreachable: {exc}"

    if status != 200:
        return False, f"HTTP {status}: {body[:200]}"
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return False, f"HTTP 200 but response is not JSON: {body[:200]}"
    if payload.get("status") != "ok":
        return False, f"status is {payload.get('status')!r}, expected 'ok'"
    return True, f"healthy (version {payload.get('version', 'unknown')})"


def wait_for_health(
    url: str,
    retries: int = 10,
    interval: float = 2.0,
    timeout: float = 2.0,
    opener=None,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> bool:
    """Poll until healthy or retries are exhausted. True means healthy."""
    if retries < 1:
        raise ValueError("retries must be at least 1")
    for attempt in range(1, retries + 1):
        healthy, detail = check_once(url, timeout=timeout, opener=opener)
        log(f"attempt {attempt}/{retries}: {detail}")
        if healthy:
            return True
        if attempt < retries:
            sleep(interval)
    return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Poll a /health endpoint until healthy.")
    parser.add_argument(
        "--url",
        default=os.environ.get("HEALTH_URL", DEFAULT_URL),
        help="Health endpoint URL (default: $HEALTH_URL or %(default)s)",
    )
    parser.add_argument("--retries", type=int, default=10, help="Max attempts (default: 10)")
    parser.add_argument(
        "--interval", type=float, default=2.0, help="Seconds between attempts (default: 2)"
    )
    parser.add_argument(
        "--timeout", type=float, default=2.0, help="Per-request timeout seconds (default: 2)"
    )
    args = parser.parse_args(argv)
    if args.retries < 1 or args.interval < 0 or args.timeout <= 0:
        parser.error("--retries must be >= 1, --interval >= 0 and --timeout > 0")
    return args


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as exc:  # argparse exits 2 on usage errors
        return int(exc.code) if isinstance(exc.code, int) else 2
    healthy = wait_for_health(args.url, args.retries, args.interval, args.timeout)
    if healthy:
        print(f"OK: {args.url} is healthy")
        return 0
    print(f"FAIL: {args.url} did not become healthy after {args.retries} attempts")
    return 1


if __name__ == "__main__":
    sys.exit(main())
