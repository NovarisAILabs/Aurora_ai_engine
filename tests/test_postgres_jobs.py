"""Offline contract checks for the opt-in PostgreSQL queue adapter."""
import hashlib
from core.postgres_jobs import PostgresJobStore

def test_postgres_adapter_is_lazy_and_exposes_job_store_contract():
    assert PostgresJobStore.backend == "postgresql"
    required = {"create", "claim", "claim_next", "heartbeat", "recover_expired_leases",
                "complete", "fail", "fail_queued", "cancel", "fail_interrupted",
                "queued_ids", "get", "get_download", "queue_snapshot", "usage", "event_details"}
    assert required.issubset(set(dir(PostgresJobStore)))

def test_owner_digest_is_one_way_and_stable():
    digest = PostgresJobStore._owner_digest("tenant-example")
    assert digest == hashlib.sha256(b"tenant-example").hexdigest()
    assert digest != "tenant-example"

def test_database_url_is_required_before_connecting():
    try:
        PostgresJobStore("", ".", 24)
    except ValueError as exc:
        assert "AURORA_SHARED_DATABASE_URL" in str(exc)
    else:
        raise AssertionError("empty database URL must be rejected")