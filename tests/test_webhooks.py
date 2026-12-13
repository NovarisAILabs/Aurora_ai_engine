"""Durable webhook outbox and delivery signature tests."""
import hashlib
import hmac
import json
from urllib.error import URLError

import pytest

from core.webhooks import WebhookStore, deliver_one


def test_webhook_url_requires_operator_allowlisted_https_host(tmp_path):
    store = WebhookStore(tmp_path / "hooks.sqlite3", {"hooks.example.com"})
    assert store.validate_url("https://hooks.example.com/events") == "https://hooks.example.com/events"
    for url in (
        "http://hooks.example.com/events",
        "https://not-allowed.example/events",
        "https://127.0.0.1/events",
        "https://hooks.example.com:8443/events",
        "https://user:pass@hooks.example.com/events",
        "https://hooks.example.com/events?token=secret",
    ):
        with pytest.raises(ValueError):
            store.validate_url(url)


def test_subscription_is_tenant_scoped_and_secret_is_not_listed(tmp_path):
    store = WebhookStore(tmp_path / "hooks.sqlite3", {"hooks.example.com"})
    created = store.create_subscription("tenant:a", "https://hooks.example.com/events")
    assert len(created["signing_secret"]) >= 40
    assert store.list_subscriptions("tenant:b") == []
    listed = store.list_subscriptions("tenant:a")
    assert listed[0]["subscription_id"] == created["subscription_id"]
    assert "signing_secret" not in listed[0]
    assert store.delete_subscription("tenant:a", created["subscription_id"])
    assert store.list_subscriptions("tenant:a")[0]["active"] is False


def test_outbox_is_durable_deduplicated_and_tenant_scoped(tmp_path):
    path = tmp_path / "hooks.sqlite3"
    store = WebhookStore(path, {"hooks.example.com"})
    sub = store.create_subscription("tenant:a", "https://hooks.example.com/events")
    digest = store.owner_digest("tenant:a")
    assert store.enqueue(digest, "job-1:job.completed", "job.completed", {"job_id": "job-1"}) == 1
    assert store.enqueue(digest, "job-1:job.completed", "job.completed", {"job_id": "job-1"}) == 1
    reopened = WebhookStore(path, {"hooks.example.com"})
    item = reopened.claim_due()
    assert item["subscription_id"] == sub["subscription_id"]
    assert item["payload"]["data"]["job_id"] == "job-1"
    assert reopened.claim_due() is None


def test_delivery_signs_raw_payload_and_marks_success(tmp_path, monkeypatch):
    store = WebhookStore(tmp_path / "hooks.sqlite3", {"hooks.example.com"})
    sub = store.create_subscription("tenant:a", "https://hooks.example.com/events")
    store.enqueue(store.owner_digest("tenant:a"), "job-2:job.completed", "job.completed", {"job_id": "job-2"})
    captured = {}

    class Response:
        status = 204
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, limit): return b""

    class Opener:
        def open(self, request, timeout):
            captured["headers"] = dict(request.header_items())
            captured["body"] = request.data
            return Response()

    monkeypatch.setattr("core.webhooks.build_opener", lambda *args: Opener())
    assert deliver_one(store)
    headers = {k.lower(): v for k, v in captured["headers"].items()}
    timestamp = headers["x-aurora-timestamp"]
    expected = hmac.new(sub["signing_secret"].encode(), timestamp.encode() + b"." + captured["body"], hashlib.sha256).hexdigest()
    assert headers["x-aurora-signature"] == "sha256=" + expected
    assert store.outbox_counts() == {"delivered": 1}


def test_failed_delivery_is_scheduled_for_retry(tmp_path, monkeypatch):
    store = WebhookStore(tmp_path / "hooks.sqlite3", {"hooks.example.com"})
    store.create_subscription("tenant:a", "https://hooks.example.com/events")
    store.enqueue(store.owner_digest("tenant:a"), "job-3:job.failed", "job.failed", {"job_id": "job-3"})

    class Opener:
        def open(self, request, timeout):
            raise URLError("temporary failure")

    monkeypatch.setattr("core.webhooks.build_opener", lambda *args: Opener())
    assert deliver_one(store)
    assert store.outbox_counts() == {"retry": 1}
