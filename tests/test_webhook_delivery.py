"""Durable webhook outbox and dispatcher regression tests."""
import hashlib
import hmac
import json
import pytest
from core.jobs import JobStore
from core.webhook_delivery import WebhookDispatcher, _load_targets

class FakeResponse:
    def __init__(self, status_code): self.status_code = status_code

def _setup(tmp_path):
    output=tmp_path/"out"; output.mkdir()
    store=JobStore(tmp_path/"jobs.sqlite3",output)
    job=store.create("tenant:acme",{"engine_type":"document"},"Report","document")
    return store,job,output

def test_job_queued_event_is_durable_and_tenant_scoped(tmp_path):
    store,job,_=_setup(tmp_path)
    assert [e["event_type"] for e in store.webhook_deliveries("tenant:acme",job)]==["job.queued"]
    assert store.webhook_deliveries("tenant:other",job) is None
    reopened=JobStore(store.database_path,store.output_dir)
    assert reopened.webhook_deliveries("tenant:acme",job)[0]["state"]=="queued"

def test_completion_and_failure_events_are_atomic(tmp_path):
    store,job,output=_setup(tmp_path); assert store.claim(job)=={"engine_type":"document"}
    artifact=output/"report.txt"; artifact.write_text("verified report",encoding="utf-8")
    store.complete(job,str(artifact),artifact.name,"text/plain",artifact.stat().st_size,"local","generated",12)
    events=store.webhook_deliveries("tenant:acme",job)
    assert [e["event_type"] for e in events]==["job.queued","job.completed"]
    assert events[-1]["state"]=="queued" and "request_json" not in json.dumps(events)
    job2=store.create("tenant:acme",{"engine_type":"document"},"Broken","document")
    store.claim(job2); store.fail(job2,"provider unavailable")
    assert store.webhook_deliveries("tenant:acme",job2)[-1]["event_type"]=="job.failed"

def test_failed_queue_submission_and_interrupted_job_emit_events(tmp_path):
    store,job,_=_setup(tmp_path); store.fail_queued(job,"worker unavailable")
    assert store.webhook_deliveries("tenant:acme",job)[-1]["event_type"]=="job.failed"
    job2=store.create("tenant:acme",{"engine_type":"document"},"Interrupted","document")
    store.claim(job2); assert store.fail_interrupted()==1
    assert store.webhook_deliveries("tenant:acme",job2)[-1]["event_type"]=="job.failed"

def test_webhook_config_requires_https_allowlisted_host_and_secret(monkeypatch):
    monkeypatch.setenv("AURORA_WEBHOOK_ALLOWED_HOSTS","hooks.example.com")
    monkeypatch.setenv("AURORA_WEBHOOKS_JSON",json.dumps({"tenant:acme":{"url":"http://hooks.example.com/cb","secret":"s"*40}}))
    with pytest.raises(RuntimeError): _load_targets()
    monkeypatch.setenv("AURORA_WEBHOOKS_JSON",json.dumps({"tenant:acme":{"url":"https://other.example.com/cb","secret":"s"*40}}))
    with pytest.raises(RuntimeError): _load_targets()
    monkeypatch.setenv("AURORA_WEBHOOKS_JSON",json.dumps({"tenant:acme":{"url":"https://hooks.example.com:8443/cb","secret":"s"*40}}))
    with pytest.raises(RuntimeError): _load_targets()

def test_dispatcher_signs_delivery_and_marks_success(tmp_path,monkeypatch):
    store,job,_=_setup(tmp_path); digest=hashlib.sha256(b"tenant:acme").hexdigest()
    dispatcher=WebhookDispatcher(store); dispatcher.targets={digest:type("Target",(),{"url":"https://hooks.example.com/cb","secret":"s"*40})()}
    calls=[]
    def post(url,data,headers,timeout,allow_redirects):
        calls.append((url,data,headers,timeout,allow_redirects)); return FakeResponse(204)
    monkeypatch.setattr("core.webhook_delivery.requests.post",post)
    assert dispatcher.dispatch_once()
    url,body,headers,timeout,redirects=calls[0]
    assert url=="https://hooks.example.com/cb"
    assert headers["X-Aurora-Signature"]=="sha256="+hmac.new(b"s"*40,body,hashlib.sha256).hexdigest()
    assert headers["X-Aurora-Delivery"] and redirects is False
    assert store.webhook_deliveries("tenant:acme",job)[0]["state"]=="delivered"

def test_dispatcher_retries_and_manual_retry_is_owner_scoped(tmp_path,monkeypatch):
    store,job,_=_setup(tmp_path); digest=hashlib.sha256(b"tenant:acme").hexdigest()
    dispatcher=WebhookDispatcher(store,max_attempts=1)
    dispatcher.targets={digest:type("Target",(),{"url":"https://hooks.example.com/cb","secret":"s"*40})()}
    monkeypatch.setattr("core.webhook_delivery.requests.post",lambda *a,**k:FakeResponse(503))
    assert dispatcher.dispatch_once()
    event=store.webhook_deliveries("tenant:acme",job)[0]
    assert event["state"]=="failed"
    assert not store.retry_webhook_delivery("tenant:other",job,event["delivery_id"])
    assert store.retry_webhook_delivery("tenant:acme",job,event["delivery_id"])
    assert store.webhook_deliveries("tenant:acme",job)[0]["state"]=="queued"

def test_missing_tenant_endpoint_is_skipped_without_network(tmp_path,monkeypatch):
    store,job,_=_setup(tmp_path); dispatcher=WebhookDispatcher(store); dispatcher.targets={}
    monkeypatch.setattr("core.webhook_delivery.requests.post",lambda *a,**k:pytest.fail("network must not be called"))
    assert dispatcher.dispatch_once()
    assert store.webhook_deliveries("tenant:acme",job)[0]["state"]=="skipped"
