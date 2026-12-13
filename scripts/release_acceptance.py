#!/usr/bin/env python3
"""Run AURORA's complete release acceptance suite and save an auditable JSON report."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def fetch_json(url: str, timeout: int = 20) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"Expected a JSON object from {url}")
        return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="https://aurora-ai-engine.onrender.com")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--startup-timeout", type=int, default=900)
    parser.add_argument("--strict-ai-video", action="store_true")
    parser.add_argument("--report-path", default="artifacts/release-acceptance.json")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    started_at = datetime.now(timezone.utc)
    command = [
        sys.executable, "scripts/live_smoke.py",
        "--base-url", base_url,
        "--timeout", str(args.timeout),
        "--startup-timeout", str(args.startup_timeout),
    ]
    if args.strict_ai_video:
        command.append("--strict-ai-video")

    started = time.monotonic()
    process = subprocess.run(command, text=True, capture_output=True, check=False)
    elapsed_seconds = round(time.monotonic() - started, 2)
    output = (process.stdout or "") + (("\n" + process.stderr) if process.stderr else "")
    print(output, end="" if output.endswith("\n") else "\n")

    checks = []
    for line in output.splitlines():
        match = re.match(r"\[(PASS|FAIL)\]\s+(.+)", line.strip())
        if match:
            checks.append({"status": match.group(1).lower(), "detail": match.group(2)})
    result_match = re.search(r"Result:\s*(\d+)\s*/\s*(\d+)\s*checks passed\.", output)
    summary = {
        "passed": int(result_match.group(1)) if result_match else None,
        "total": int(result_match.group(2)) if result_match else None,
    }

    health = readiness = None
    endpoint_errors = []
    for name, path in (("health", "/health"), ("readiness", "/readyz")):
        try:
            data = fetch_json(base_url + path)
            if name == "health":
                health = data
            else:
                readiness = data
        except (OSError, ValueError, urllib.error.URLError) as exc:
            endpoint_errors.append(f"{path}: {exc}")

    report = {
        "project": "AURORA Creation Engine",
        "suite": "final-production-acceptance",
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "duration_seconds": elapsed_seconds,
        "exit_code": process.returncode,
        "status": "passed" if process.returncode == 0 else "failed",
        "strict_ai_video_included": args.strict_ai_video,
        "summary": summary,
        "checks": checks,
        "health": health,
        "readiness": readiness,
        "endpoint_errors": endpoint_errors,
        "stdout": process.stdout,
        "stderr": process.stderr,
    }

    report_path = Path(args.report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Release acceptance report: {report_path}")
    print(f"Release acceptance status: {report['status']} ({summary['passed']}/{summary['total']} checks reported)")
    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
