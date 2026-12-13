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
