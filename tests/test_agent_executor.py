"""Tests for the allowlisted multi-step agent executor."""
import os
import pytest

from core.agent_executor import execute_agent_step, _resolve_references
from core.postgres_agent_workflows import PostgresWorkflowAgentStore
from schemas import AgentWorkflowSubmissionRequest


def test_workflow_input_can_reference_prior_step_output():
    context = {"1": {"result": 7.5, "items": [3, 4]}}
    assert _resolve_references({"values": [{"$ref": 1, "path": ["result"]}]}, context) == {
        "values": [7.5]
    }


def test_workflow_reference_rejects_missing_or_invalid_path():
    with pytest.raises(ValueError, match="not available"):
        _resolve_references({"value": {"$ref": 9}}, {})
    with pytest.raises(ValueError, match="could not be resolved"):
        _resolve_references({"value": {"$ref": 1, "path": ["missing"]}}, {"1": {"ok": True}})


def test_executor_runs_only_allowlisted_deterministic_tools():
    result = execute_agent_step("aurora.math.evaluate", {"expression": "2 + 2"}, {})
    assert result == 4
    with pytest.raises(ValueError, match="not enabled"):
        execute_agent_step("aurora.translation.translate", {"text": "hello"}, {})
    with pytest.raises(ValueError, match="registered action contract"):
        execute_agent_step("aurora.math.evaluate", {"expression": "2+2", "unexpected": True}, {})
    with pytest.raises(ValueError, match="400 characters"):
        execute_agent_step("aurora.math.evaluate", {"expression": "1" * 401}, {})


def test_agent_workflow_schema_bounds_steps_and_action_types():
    valid = AgentWorkflowSubmissionRequest.model_validate({
        "goal": "Calculate and summarize",
        "steps": [
            {"action": "aurora.math.evaluate", "input": {"expression": "2+2"}},
            {"action": "aurora.math.summarize", "input": {"values": [{"$ref": 1}]},
             "requires_approval": True},
        ],
    })
    assert len(valid.steps) == 2
    with pytest.raises(Exception):
        AgentWorkflowSubmissionRequest.model_validate({
            "goal": "Invalid tool",
            "steps": [{"action": "aurora.translation.translate", "input": {"text": "hello"}}],
        })
    with pytest.raises(Exception):
        AgentWorkflowSubmissionRequest.model_validate({
            "goal": "Too many",
            "steps": [{"action": "aurora.math.evaluate", "input": {"expression": "1"}}] * 13,
        })


def test_postgres_agent_workflow_persists_steps_checkpoints_and_resumes():
    url = os.getenv("AURORA_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("AURORA_TEST_POSTGRES_URL is not configured.")
    store = PostgresWorkflowAgentStore(url)
    owner = "tenant:multi-step-agent-test"
    workflow = store.create_workflow(owner, "Calculate then summarize", [
        {"action": "aurora.math.evaluate", "input": {"expression": "2 + 2"}},
        {"action": "aurora.math.summarize", "input": {"values": [{"$ref": 1}]},
         "requires_approval": True},
    ])
    task_id = workflow["approval_id"]
    assert store.get("other-tenant", task_id) is None
    approved = store.approve(owner, task_id)
    assert approved["state"] == "approved"
    started = store.start_workflow(task_id, approved["request"]["agent_workflow"])
    assert started["state"] == "queued"
    first = store.claim_next_step("agent-test-worker", 60)
    assert first and first["ordinal"] == 1
    first_output = execute_agent_step(first["action"], first["input"], first["context"])
    assert store.complete_step(first["step_id"], first["lease_token"], first_output)
    waiting = store.get(owner, task_id)
    assert waiting["state"] == "waiting_approval"
    assert waiting["steps"][1]["state"] == "waiting_approval"
    assert store.approve_workflow_step(owner, task_id, 2)
    second = store.claim_next_step("agent-test-worker", 60)
    assert second and second["ordinal"] == 2
    second_output = execute_agent_step(second["action"], second["input"], second["context"])
    assert second_output["count"] == 1
    assert store.complete_step(second["step_id"], second["lease_token"], second_output)
    finished = store.get(owner, task_id)
    assert finished["state"] == "completed"
    assert [step["state"] for step in finished["steps"]] == ["completed", "completed"]
    assert any(event["event_type"] == "step.completed" for event in finished["events"])
