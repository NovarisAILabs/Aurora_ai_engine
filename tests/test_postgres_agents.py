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


@pytest.mark.integration
def test_postgres_agent_approval_journal_persists_and_isolates_tenants():
    url = os.getenv("AURORA_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("AURORA_TEST_POSTGRES_URL is not configured.")
    store = PostgresAgentStore(url)
    proposal = store.create("tenant:agent-test", "Create a report", {"engine_type": "document"})
    assert store.get("tenant:other", proposal["approval_id"]) is None
    approved = store.approve("tenant:agent-test", proposal["approval_id"])
    assert approved["state"] == "approved"
    assert store.approve("tenant:agent-test", proposal["approval_id"]) is None
    assert store.mark_submitted(proposal["approval_id"], "job-agent-test-" + proposal["approval_id"])
    current = store.get("tenant:agent-test", proposal["approval_id"])
    assert current["state"] == "queued"
    assert current["steps"][0]["action"] == "creation_job"
    assert current["steps"][0]["state"] == "queued"
    store.sync_job_status(proposal["approval_id"], {
        "job_id": current["job_id"], "state": "completed", "filename": "report.docx"
    })
    completed = store.get("tenant:agent-test", proposal["approval_id"])
    assert completed["state"] == "completed"
    assert completed["steps"][0]["state"] == "completed"
