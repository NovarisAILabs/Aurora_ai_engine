"""PostgreSQL webhook store integration tests."""
import os
import uuid

import pytest

from core.postgres_webhooks import PostgresWebhookStore


@pytest.mark.skipif(not os.getenv("AURORA_TEST_POSTGRES_URL"), reason="PostgreSQL integration URL not configured")
def test_postgres_webhook_subscription_and_delivery_outbox():
    store = PostgresWebhookStore(
        os.environ["AURORA_TEST_POSTGRES_URL"],
        allowed_hosts={"hooks.example.com"},
    )
    owner = "webhook-tenant-" + uuid.uuid4().hex
    subscription = store.create_subscription(owner, "https://hooks.example.com/events")
    assert subscription["signing_secret"]
    assert store.list_subscriptions(owner)[0]["subscription_id"] == subscription["subscription_id"]

    count = store.enqueue(
        store.owner_digest(owner), "job-123:job.completed", "job.completed",
        {"job_id": "job-123", "state": "completed"},
    )
    assert count == 1
    item = store.claim_due()
    assert item is not None
    assert item["payload"]["type"] == "job.completed"
    assert store.mark_delivered(item["delivery_id"], 204)
    assert store.list_deliveries(owner)[0]["state"] == "delivered"

    assert store.delete_subscription(owner, subscription["subscription_id"])
    with pytest.raises(ValueError):
        store.create_subscription(owner, "http://hooks.example.com/events")
