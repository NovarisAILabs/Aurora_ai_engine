"""Leased worker runtime for AURORA's durable SQLite queue.

API and worker processes must share the same local persistent filesystem.
SQLite is not a cross-host distributed broker.
"""
from __future__ import annotations
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

log = logging.getLogger("aurora.job_worker")


class JobWorker:
    def __init__(self, store, handler: Callable[[str, dict[str, Any], str], None],
                 concurrency: int = 2, lease_seconds: int = 180,
                 poll_seconds: float = 1.0, worker_id: str = "aurora-worker") -> None:
        self.store = store
        self.handler = handler
        self.concurrency = max(1, min(8, int(concurrency)))
        self.lease_seconds = max(30, int(lease_seconds))
        self.poll_seconds = max(0.1, float(poll_seconds))
        self.worker_id = str(worker_id)[:120]
        self.stop_event = threading.Event()

    def stop(self) -> None:
        self.stop_event.set()

    def _run_claimed(self, item: dict[str, Any]) -> None:
        stopped = threading.Event()
        job_id, token = item["job_id"], item["lease_token"]

        def heartbeat_loop() -> None:
            while not stopped.wait(max(5, self.lease_seconds // 3)):
                try:
                    if not self.store.heartbeat(job_id, token, self.lease_seconds):
                        log.error("Lost lease for job %s; stale result cannot be committed", job_id)
                        return
                except Exception:
                    log.exception("Lease renewal failed for job %s", job_id)
                    return

        heartbeat = threading.Thread(target=heartbeat_loop, name=f"aurora-lease-{job_id[:8]}", daemon=True)
        heartbeat.start()
        try:
            self.handler(job_id, item["payload"], token)
        except Exception:
            log.exception("Unhandled worker error for job %s", job_id)
            self.store.fail(job_id, "Worker failed unexpectedly.", lease_token=token)
        finally:
            stopped.set()
            heartbeat.join(timeout=2)

    def run_forever(self) -> None:
        active = set()
        next_recovery = 0.0
        with ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="aurora-job") as pool:
            while not self.stop_event.is_set() or active:
                active = {future for future in active if not future.done()}
                if time.monotonic() >= next_recovery:
                    try:
                        recovered = self.store.recover_expired_leases()
                        if recovered:
                            log.warning("Marked %s expired worker leases as failed", recovered)
                    except Exception:
                        log.exception("Could not recover expired worker leases")
                    next_recovery = time.monotonic() + 5.0
                if not self.stop_event.is_set() and len(active) < self.concurrency:
                    try:
                        item = self.store.claim_next(self.worker_id, self.lease_seconds)
                    except Exception:
                        log.exception("Could not claim a durable creation job")
                        item = None
                    if item is not None:
                        active.add(pool.submit(self._run_claimed, item))
                        continue
                self.stop_event.wait(self.poll_seconds)
