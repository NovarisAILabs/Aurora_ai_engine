"""Approval-gated agent task store tests."""
from core.agent_approvals import AgentApprovalStore

def test_approval_is_tenant_scoped_single_use_and_persistent(tmp_path):
    path=tmp_path/"approvals.sqlite3"
    store=AgentApprovalStore(path)
    item=store.create("tenant:a","Create a report",{"engine_type":"document"})
    assert store.get("tenant:b",item["approval_id"]) is None
    approved=store.approve("tenant:a",item["approval_id"])
    assert approved["state"]=="approved"
    assert approved["request"]["engine_type"]=="document"
    assert store.approve("tenant:a",item["approval_id"]) is None
    reopened=AgentApprovalStore(path)
    assert reopened.get("tenant:a",item["approval_id"])["state"]=="approved"

def test_reject_only_pending_approval(tmp_path):
    store=AgentApprovalStore(tmp_path/"approvals.sqlite3")
    item=store.create("tenant:a","Create a report",{})
    assert store.reject("tenant:a",item["approval_id"]) is True
    assert store.reject("tenant:a",item["approval_id"]) is False
    assert store.get("tenant:a",item["approval_id"])["state"]=="rejected"


def test_api_proposal_waits_for_approval_then_queues_job(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi.testclient import TestClient
    import main
    from core.jobs import JobStore
    from core.runtime import RateLimiter

    output = tmp_path / "outputs"
    output.mkdir()
    approvals = AgentApprovalStore(tmp_path / "approvals.sqlite3")
    jobs = JobStore(tmp_path / "jobs.sqlite3", output)
    executor = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(main, "AGENT_APPROVALS", approvals)
    monkeypatch.setattr(main, "JOB_STORE", jobs)
    monkeypatch.setattr(main, "JOB_EXECUTOR", executor)
    monkeypatch.setattr(main, "API_KEY", "")
    monkeypatch.setattr(main, "TENANT_KEY_HASHES", {})
    monkeypatch.setattr(main, "LIMITER", RateLimiter(0))
    monkeypatch.setattr(main, "TENANT_LIMITER", RateLimiter(0))
    monkeypatch.setattr(main, "_execute_async_job", lambda job_id: None)
    client = TestClient(main.app)
    try:
        proposed = client.post("/api/v1/agents/tasks", json={
            "goal": "Create a banner",
            "request": {"job_type": "artifact", "engine_type": "design", "mode": "structured",
                        "title": "Banner", "data": {"kind": "banner", "message": "Hello"}}
        })
        assert proposed.status_code == 202, proposed.text
        approval_id = proposed.json()["approval_id"]
        assert proposed.json()["state"] == "awaiting_approval"
        assert jobs.usage("public:" + __import__("hashlib").sha256(b"testclient").hexdigest()[:24])["queued"] == 0
        approved = client.post(f"/api/v1/agents/tasks/{approval_id}/approve")
        assert approved.status_code == 202, approved.text
        assert approved.json()["state"] == "submitted"
        assert client.post(f"/api/v1/agents/tasks/{approval_id}/approve").status_code == 409
    finally:
        executor.shutdown(wait=True)
