#!/usr/bin/env python3
"""Read-only production monitor for AURORA's public health endpoints."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def fetch_json(url: str, timeout: int) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": "AURORA-Production-Monitor/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise RuntimeError(f"{url} returned HTTP {response.status}")
        payload = json.loads(response.read(1_000_000).decode("utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"{url} returned a non-object JSON response")
    return payload


def check_endpoint(base_url: str, path: str, timeout: int, retries: int, delay: float) -> dict[str, Any]:
    url = base_url.rstrip("/") + path
    last_error = "not attempted"
    for attempt in range(retries + 1):
        try:
            payload = fetch_json(url, timeout)
            return {"ok": True, "url": url, "attempts": attempt + 1, "payload": payload}
        except (OSError, ValueError, RuntimeError, urllib.error.URLError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < retries:
                time.sleep(delay * (attempt + 1))
    return {"ok": False, "url": url, "attempts": retries + 1, "error": last_error}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("AURORA_BASE_URL", "https://aurora-ai-engine.onrender.com"))
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--retry-delay", type=float, default=3.0)
    parser.add_argument("--output", default="artifacts/production-monitor.json")
    args = parser.parse_args()

    if args.timeout < 1 or args.retries < 0 or args.retry_delay < 0:
        parser.error("timeout must be positive; retries and retry-delay cannot be negative")

    checks = {
        "health": check_endpoint(args.base_url, "/health", args.timeout, args.retries, args.retry_delay),
        "readiness": check_endpoint(args.base_url, "/readyz", args.timeout, args.retries, args.retry_delay),
        "runtime_metrics": check_endpoint(args.base_url, "/ops/metrics", args.timeout, args.retries, args.retry_delay),
    }
    health = checks["health"].get("payload", {})
    readiness = checks["readiness"].get("payload", {})
    metrics = checks["runtime_metrics"].get("payload", {})
    required_engines = {"spreadsheet", "presentation", "document", "design", "image", "video", "code"}
    available = set(health.get("engines", []))
    checks["engine_inventory"] = {
        "ok": required_engines.issubset(available),
        "required": sorted(required_engines),
        "available": sorted(available),
        "missing": sorted(required_engines - available),
    }
    checks["service_state"] = {
        "ok": health.get("status") == "ok" and readiness.get("status") == "ready",
        "health": health.get("status"),
        "readiness": readiness.get("status"),
    }
    checks["runtime_metrics_shape"] = {
        "ok": isinstance(metrics.get("total_requests"), int) and isinstance(metrics.get("routes"), dict),
        "total_requests": metrics.get("total_requests"),
        "total_server_errors": metrics.get("total_server_errors"),
        "in_flight": metrics.get("in_flight"),
    }
    passed = all(item.get("ok") for item in checks.values())
    report = {
        "service": "AURORA Creation Engine",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "base_url": args.base_url.rstrip("/"),
        "status": "passed" if passed else "failed",
        "checks": checks,
        "note": "Read-only monitoring; no artifact generation or paid inference is requested.",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\\n", encoding="utf-8")
    for name, item in checks.items():
        print(f"[{'PASS' if item.get('ok') else 'FAIL'}] {name}")
    print(f"Production monitor: {report['status']} ({sum(bool(x.get('ok')) for x in checks.values())}/{len(checks)} checks)")
    print(f"Report: {output}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
