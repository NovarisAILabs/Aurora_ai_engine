"""Regression tests for leased, durable worker execution."""
import threading
import time
from core.jobs import JobStore
from core.job_worker import JobWorker


def _store(tmp_path):
    output = tmp_path / "output"
    output.mkdir(exist_ok=True)
    return JobStore(tmp_path / "jobs.sqlite3", output), output


def test_claim_next_is_atomic_across_store_instances(tmp_path):
    first, _ = _store(tmp_path)
    second = JobStore(tmp_path / "jobs.sqlite3", tmp_path / "output")
    job_id = first.create("tenant:a", {"engine_type": "document"}, "One report", "document")
    barrier = threading.Barrier(2)
    claims = []
    def claim(store, worker):
        barrier.wait()
        claims.append(store.claim_next(worker, 60))
    threads = [threading.Thread(target=claim, args=(first, "worker-a")),
               threading.Thread(target=claim, args=(second, "worker-b"))]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    winners = [item for item in claims if item]
    assert len(winners) == 1
    assert winners[0]["job_id"] == job_id
    assert winners[0]["payload"]["engine_type"] == "document"


def test_heartbeat_and_lease_token_fence_completion(tmp_path):
    store, output = _store(tmp_path)
    job_id = store.create("tenant:a", {"engine_type": "document"}, "Lease test", "document")
    claim = store.claim_next("worker-a", 30)
    assert claim["job_id"] == job_id
    assert store.heartbeat(job_id, claim["lease_token"], 45)
    artifact = output / "test.txt"
    artifact.write_text("verified output", encoding="utf-8")
    args = (job_id, str(artifact), "test.txt", "text/plain", artifact.stat().st_size, "local", "generated", 1)
    assert not store.complete(*args, lease_token="wrong-token")
    assert store.get("tenant:a", job_id)["state"] == "running"
    assert store.complete(*args, lease_token=claim["lease_token"])
    assert store.get("tenant:a", job_id)["state"] == "completed"


def test_expired_worker_lease_fails_without_automatic_rerun(tmp_path):
    store, _ = _store(tmp_path)
    job_id = store.create("tenant:a", {"engine_type": "document"}, "Crash test", "document")
    claim = store.claim_next("worker-a", 30)
    with store._connection() as db:
        db.execute("UPDATE creation_jobs SET lease_expires_at=? WHERE job_id=?", (time.time() - 1, job_id))
    assert store.recover_expired_leases() == 1
    assert store.get("tenant:a", job_id)["state"] == "failed"
    assert store.claim_next("worker-b", 30) is None
    assert not store.fail(job_id, "late worker", lease_token=claim["lease_token"])


def test_worker_claims_and_runs_queued_job(tmp_path):
    store, _ = _store(tmp_path)
    job_id = store.create("tenant:a", {"engine_type": "document"}, "Worker test", "document")
    handled = []
    def handler(received_id, payload, lease_token):
        handled.append((received_id, payload["engine_type"], bool(lease_token)))
        store.fail(received_id, "test handler completed", lease_token=lease_token)
    worker = JobWorker(store, handler, concurrency=1, lease_seconds=30, poll_seconds=0.05)
    thread = threading.Thread(target=worker.run_forever)
    thread.start()
    deadline = time.time() + 2
    while time.time() < deadline and not handled: time.sleep(0.02)
    worker.stop()
    thread.join(timeout=2)
    assert handled == [(job_id, "document", True)]
    assert store.get("tenant:a", job_id)["state"] == "failed"
