"""Durable PostgreSQL agent journal contract and integration tests."""
import hashlib
import os
import pytest
from core.postgres_agents import PostgresAgentStore


def test_postgres_agent_store_contract_is_explicit_and_tenant_scoped():
    required = {"create", "get", "approve", "reject", "mark_submitted", "mark_failed",
                "sync_job_status", "migrate_from_sqlite", "cancel"}
    assert required.issubset(set(dir(PostgresAgentStore)))
    assert PostgresAgentStore.backend == "postgresql"
    assert PostgresAgentStore._owner("tenant:a") == hashlib.sha256(b"tenant:a").hexdigest()
    assert PostgresAgentStore._owner("tenant:a") != "tenant:a"


def test_postgres_agent_store_requires_database_before_connecting():
    with pytest.raises(ValueError, match="AURORA_SHARED_DATABASE_URL"):
        PostgresAgentStore("")


def test_postgres_agent_journal_tracks_shared_worker_lifecycle(tmp_path):
    url = os.getenv("AURORA_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("AURORA_TEST_POSTGRES_URL is not configured.")
    from core.postgres_jobs import PostgresJobStore
    store = PostgresAgentStore(url)
    output = tmp_path / "agent-output"
    output.mkdir()
    jobs = PostgresJobStore(url, output)
    owner = "tenant:agent-test"
    proposal = store.create(owner, "Create a report", {"engine_type": "document"})
    assert store.get("tenant:other", proposal["approval_id"]) is None
    approved = store.approve(owner, proposal["approval_id"])
    assert approved["state"] == "approved"
    assert store.approve(owner, proposal["approval_id"]) is None
    job_id = jobs.create(owner, {"mode": "structured"}, "Agent report", "document")
    assert store.mark_submitted(proposal["approval_id"], job_id)
    current = store.get(owner, proposal["approval_id"])
    assert current["state"] == "queued"
    assert current["steps"][0]["action"] == "creation_job"
    assert current["steps"][0]["state"] == "queued"
    claimed = jobs.claim_next("agent-integration-worker", 60)
    assert claimed and claimed["job_id"] == job_id
    running = store.get(owner, proposal["approval_id"])
    assert running["state"] == "running"
    assert running["steps"][0]["state"] == "running"
    artifact = output / "agent-report.docx"
    artifact.write_bytes(b"x" * 600)
    assert jobs.complete(job_id, str(artifact), artifact.name, "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                         artifact.stat().st_size, "test", "generated", 10, lease_token=claimed["lease_token"])
    completed = store.get(owner, proposal["approval_id"])
    assert completed["state"] == "completed"
    assert completed["steps"][0]["state"] == "completed"
