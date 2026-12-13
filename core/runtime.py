"""Runtime helpers for the orchestrator: safe output storage, slugs and rate limiting.

Kept free of web-framework imports so it can be unit-tested on its own.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Deque, Dict, Optional

log = logging.getLogger("aurora.runtime")


def make_slug(title: str, max_len: int = 60) -> str:
    """Filesystem-safe lowercase slug for generated file names."""
    slug = re.sub(r"[^a-z0-9]+", "_", title.strip().lower()).strip("_")
    return slug[:max_len] or "artifact"


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = tempfile.NamedTemporaryFile(dir=path, prefix=".probe_", delete=True)
        probe.close()
        return True
    except OSError:
        return False


def resolve_output_dir(preferred: Optional[str] = None) -> Path:
    """Return a directory the process can really write to.

    The old orchestrator used a relative ``generated/`` folder. In containers that
    run as a non-root user (Hugging Face Spaces uses uid 1000) that folder is often
    not writable, which crashed every request after the file was built. We probe the
    preferred location and fall back to the system temp dir instead of crashing.
    """
    candidates = []
    if preferred:
        candidates.append(Path(preferred))
    candidates.append(Path(tempfile.gettempdir()) / "aurora_generated")
    for candidate in candidates:
        if _is_writable_dir(candidate):
            if preferred and str(candidate) != str(Path(preferred)):
                log.warning("Output dir %s is not writable, using %s", preferred, candidate)
            return candidate
    raise RuntimeError(f"No writable output directory found (tried: {[str(c) for c in candidates]})")


def purge_stale(directory: Path, max_age_seconds: int) -> int:
    """Delete files older than ``max_age_seconds``. Returns how many were removed."""
    removed = 0
    cutoff = time.time() - max_age_seconds
    try:
        entries = list(directory.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_file() and not entry.name.startswith(".") and entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def safe_unlink(path: Optional[Path]) -> None:
    if path is None:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


class RateLimiter:
    """Small in-memory sliding-window limiter (per process, per key)."""

    def __init__(self, limit: int, window_seconds: int = 60) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.limit <= 0:  # disabled
            return True
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            # Drop idle keys so the dict cannot grow without bound.
            if len(self._hits) > 5000:
                for stale in [k for k, v in self._hits.items() if not v]:
                    del self._hits[stale]
            return True

    def retry_after(self, key: str) -> int:
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return 1
            return max(1, int(self.window - (time.monotonic() - hits[0])) + 1)


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default
