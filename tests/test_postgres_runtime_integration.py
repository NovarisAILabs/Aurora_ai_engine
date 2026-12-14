"""Cross-store integration: job transitions enqueue webhooks atomically."""
import os
import uuid
from pathlib import Path

import pytest

from core.postgres_jobs import PostgresJobStore
from core.postgres_webhooks import PostgresWebhookStore


@pytest.mark.skipif(not os.getenv("AURORA_TEST_POSTGRES_URL"), reason="PostgreSQL integration URL not configured")
def test_job_completion_and_webhook_outbox_share_postgres_transaction(tmp_path: Path):
    url = os.environ["AURORA_TEST_POSTGRES_URL"]
    owner = "atomic-event-" + uuid.uuid4().hex
    hooks = PostgresWebhookStore(url, allowed_hosts={"hooks.example.com"})
    subscription = hooks.create_subscription(owner, "https://hooks.example.com/events")
    jobs = PostgresJobStore(url, tmp_path)
    job_id = jobs.create(owner, {"engine_type": "document"}, "atomic", "document")
    payload = jobs.claim(job_id)
    assert payload is not None
    artifact = tmp_path / "atomic.txt"
    artifact.write_text("completed")
    assert jobs.complete(job_id, str(artifact), artifact.name, "text/plain",
                         artifact.stat().st_size, "test", "generated", 1)
    delivery = hooks.claim_due()
    assert delivery is not None
    assert delivery["event_type"] == "job.completed"
    assert delivery["payload"]["data"]["job_id"] == job_id
    assert hooks.delete_subscription(owner, subscription["subscription_id"])


class FakeArtifactStore:
    bucket = "aurora-test"

    def __init__(self):
        self.uploaded = []

    def upload_file(self, path, *, tenant_id, job_id, filename, content_type):
        key = f"aurora-artifacts/{tenant_id}/{job_id}/{filename}"
        self.uploaded.append(key)
        return {"bucket": self.bucket, "key": key}


@pytest.mark.skipif(not os.getenv("AURORA_TEST_POSTGRES_URL"), reason="PostgreSQL integration URL not configured")
def test_postgres_jobs_store_artifacts_in_shared_object_store(tmp_path: Path):
    storage = FakeArtifactStore()
    store = PostgresJobStore(os.environ["AURORA_TEST_POSTGRES_URL"], tmp_path, artifact_store=storage)
    owner = "object-store-" + uuid.uuid4().hex
    job_id = store.create(owner, {"engine_type": "document"}, "shared", "document")
    store.claim(job_id)
    artifact = tmp_path / "shared.txt"
    artifact.write_text("shared output")
    assert store.complete(job_id, str(artifact), artifact.name, "text/plain",
                          artifact.stat().st_size, "test", "generated", 1)
    assert not artifact.exists()
    download = store.get_download(owner, job_id)
    assert download["object_key"] in storage.uploaded
