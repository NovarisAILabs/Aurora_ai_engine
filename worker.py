"""Run AURORA's separate leased creation worker."""
from __future__ import annotations
import logging
import os
import signal
import uuid
import threading
import main
from core.agent_executor import AgentStepWorker
from core.job_worker import JobWorker


def run() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
    worker_id = os.getenv("AURORA_WORKER_ID", f"aurora-worker-{uuid.uuid4().hex[:10]}")
    worker = JobWorker(
        main.JOB_STORE,
        main._execute_claimed_job,
        concurrency=int(os.getenv("AURORA_JOB_WORKER_CONCURRENCY", "2")),
        lease_seconds=main.JOB_LEASE_SECONDS,
        poll_seconds=float(os.getenv("AURORA_JOB_WORKER_POLL_SECONDS", "1")),
        worker_id=worker_id,
    )
    agent_worker = None
    agent_thread = None
    if main.JOB_BACKEND == "postgres" and hasattr(main.AGENT_APPROVALS, "claim_next_step"):
        agent_worker = AgentStepWorker(
            main.AGENT_APPROVALS,
            concurrency=int(os.getenv("AURORA_AGENT_WORKER_CONCURRENCY", "2")),
            lease_seconds=int(os.getenv("AURORA_AGENT_WORKER_LEASE_SECONDS", "120")),
            poll_seconds=float(os.getenv("AURORA_AGENT_WORKER_POLL_SECONDS", "1")),
            worker_id=worker_id + "-agents",
        )
        agent_thread = threading.Thread(target=agent_worker.run_forever, name="aurora-agent-worker", daemon=True)

    def request_stop(signum, frame):
        logging.getLogger("aurora.job_worker").info("Received shutdown signal %s", signum)
        worker.stop()
        if agent_worker:
            agent_worker.stop()
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    logging.getLogger("aurora.job_worker").info(
        "Starting %s (concurrency=%s, lease=%ss)", worker_id, worker.concurrency, worker.lease_seconds
    )
    if main.JOB_DISPATCH_MODE != "external":
        raise RuntimeError("Set AURORA_JOB_DISPATCH_MODE=external before starting the separate worker.")
    main.JOB_STORE.fail_interrupted()
    main.JOB_STORE.recover_expired_leases()
    if agent_thread:
        agent_thread.start()
    try:
        worker.run_forever()
    finally:
        if agent_worker:
            agent_worker.stop()
        if agent_thread:
            agent_thread.join(timeout=10)


if __name__ == "__main__":
    run()
