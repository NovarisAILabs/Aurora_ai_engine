"""Real PostgreSQL integration coverage for leased queue semantics.

The test suite runs when AURORA_TEST_POSTGRES_URL points at a disposable database.
"""
from __future__ import annotations

import os
import uuid
import multiprocessing
from pathlib import Path

import pytest

from core.postgres_jobs import PostgresJobStore


def _independent_worker_claim(database_url, output_dir, worker_id, result_queue):
    store = PostgresJobStore(database_url, output_dir)
    result_queue.put(store.claim_next(worker_id, 60))


@pytest.mark.skipif(not os.getenv("AURORA_TEST_POSTGRES_URL"), reason="PostgreSQL integration URL not configured")
def test_postgres_claim_contention_fencing_and_tenant_isolation(tmp_path: Path):
    store = PostgresJobStore(os.environ["AURORA_TEST_POSTGRES_URL"], tmp_path)
    tenant = "integration-" + uuid.uuid4().hex
    first = store.create(tenant, {"n": 1}, "first", "code")
    second = store.create(tenant, {"n": 2}, "second", "code")

    context = multiprocessing.get_context("spawn")
    result_queue = context.Queue()
    workers = [
        context.Process(
            target=_independent_worker_claim,
            args=(os.environ["AURORA_TEST_POSTGRES_URL"], str(tmp_path), worker_id, result_queue),
        )
        for worker_id in ("worker-a", "worker-b")
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)
        assert worker.exitcode == 0
    claims = [result_queue.get(timeout=5) for _ in workers]
    claims = [claim for claim in claims if claim is not None]
    assert len(claims) == 2
    assert {claim["job_id"] for claim in claims} == {first, second}
    assert len({claim["lease_token"] for claim in claims}) == 2

    claim = claims[0]
    assert store.heartbeat(claim["job_id"], claim["lease_token"], 60)
    assert not store.heartbeat(claim["job_id"], "not-the-lease-token", 60)
    assert store.get("different-tenant", claim["job_id"]) is None

    artifact = tmp_path / "verified-output.bin"
    artifact.write_bytes(b"aurora-integration-artifact")
    assert store.complete(
        claim["job_id"], str(artifact), artifact.name, "application/octet-stream",
        artifact.stat().st_size, "test-provider", "generated", 1,
        lease_token=claim["lease_token"],
    )
    assert not store.complete(
        claim["job_id"], str(artifact), artifact.name, "application/octet-stream",
        artifact.stat().st_size, "test-provider", "generated", 1,
        lease_token=claim["lease_token"],
    )
    assert store.get(tenant, claim["job_id"])["state"] == "completed"
