"""Offline platform acceptance and safety regression tests."""
from core.evaluation import run_evaluations
from core.platform_readiness import platform_readiness
from core.agent_runtime import plan_agent_task
from core.mcp_server import PROTOCOL_VERSION, handle_message

def test_offline_platform_evaluations_pass():
    result=run_evaluations()
    assert result["status"]=="passed"
    assert result["total"]==3 and result["passed"]==3

def test_evaluation_runner_rejects_unknown_check():
    try: run_evaluations(["network_scan"])
    except ValueError as exc: assert "Unknown evaluation checks" in str(exc)
    else: raise AssertionError("unknown evaluation must be rejected")

def test_readiness_never_claims_multi_host_without_real_adapters(monkeypatch):
    monkeypatch.setenv("AURORA_SHARED_DATABASE_URL","postgresql://example.invalid/db")
    monkeypatch.setenv("AURORA_SHARED_ARTIFACT_STORE","s3://bucket")
    result=platform_readiness("external",{"queued":0,"running":0},16)
    assert result["multi_host_ready"] is False
    assert result["checks"][1]["status"]=="unavailable"
    assert result["checks"][2]["status"]=="unavailable"

def test_agent_plan_marks_approval_and_never_claims_execution():
    plan=plan_agent_task("Prepare a research report",["research_search","create_document"])
    assert plan["execution_mode"]=="bounded_internal_workflow"
    assert plan["can_execute_arbitrary_code"] is False
    assert plan["external_side_effects"]=="not_supported"
    assert plan["steps"][0]["status"]=="awaiting_approval"

def test_mcp_initialize_ping_and_tool_listing_contract():
    caps={"capability_count":16,"capabilities":[]}
    init=handle_message({"jsonrpc":"2.0","id":"init","method":"initialize","params":{"protocolVersion":PROTOCOL_VERSION}},capabilities=caps)
    assert init["result"]["protocolVersion"]==PROTOCOL_VERSION
    assert init["result"]["serverInfo"]["name"]=="aurora-creation-engine"
    assert handle_message({"jsonrpc":"2.0","id":2,"method":"ping"},capabilities=caps)["result"]=={}
    tools=handle_message({"jsonrpc":"2.0","id":3,"method":"tools/list"},capabilities=caps)["result"]["tools"]
    assert len(tools)>=10
