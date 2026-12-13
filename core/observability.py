"""Bounded, dependency-free process telemetry for AURORA.

Only route templates and aggregate timings are retained. Request bodies, query
strings, client addresses, credentials and generated content are never recorded.
The store is process-local and intentionally bounded for small hosting plans.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

_MAX_ROUTES = 64
_SAMPLE_WINDOW = 256


class RuntimeMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._in_flight = 0
        self._total_requests = 0
        self._total_errors = 0
        self._routes: dict[str, dict[str, Any]] = {}

    def begin(self) -> float:
        """Mark a request as in flight and return its monotonic start time."""
        with self._lock:
            self._in_flight += 1
        return time.perf_counter()

    def finish(self, route: str, status_code: int, started: float) -> None:
        """Record one completed request, keeping route cardinality and samples bounded."""
        elapsed_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
        safe_route = route if route.startswith("/") and len(route) <= 120 else "unmatched"
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            self._total_requests += 1
            failed = status_code >= 500
            if failed:
                self._total_errors += 1
            if safe_route not in self._routes and len(self._routes) >= _MAX_ROUTES - 1:
                safe_route = "_other"
            item = self._routes.setdefault(
                safe_route,
                {"requests": 0, "errors": 0, "status": {}, "latency_ms": deque(maxlen=_SAMPLE_WINDOW)},
            )
            item["requests"] += 1
            item["errors"] += int(failed)
            status_key = str(int(status_code))
            item["status"][status_key] = item["status"].get(status_key, 0) + 1
            item["latency_ms"].append(round(elapsed_ms, 2))

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-safe aggregate snapshot without exposing request data."""
        with self._lock:
            routes = {}
            for route, item in self._routes.items():
                samples = sorted(item["latency_ms"])
                count = len(samples)
                routes[route] = {
                    "requests": item["requests"],
                    "errors": item["errors"],
                    "status_codes": dict(item["status"]),
                    "latency_ms": {
                        "samples": count,
                        "p50": _percentile(samples, 0.50),
                        "p95": _percentile(samples, 0.95),
                        "max": round(samples[-1], 2) if samples else 0.0,
                    },
                }
            return {
                "uptime_seconds": max(0, int(time.time() - self._started_at)),
                "in_flight": self._in_flight,
                "total_requests": self._total_requests,
                "total_server_errors": self._total_errors,
                "sample_window_per_route": _SAMPLE_WINDOW,
                "routes": routes,
            }


def _percentile(sorted_values: list[float], percentile: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, int((len(sorted_values) - 1) * percentile)))
    return round(sorted_values[index], 2)


RUNTIME_METRICS = RuntimeMetrics()
