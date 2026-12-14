"""API contract tests for the agent workflow planner endpoint."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient
import main

client = TestClient(main.app)


def test_plan_workflow_endpoint_returns_reviewable_plan_without_submission():
    response = client.post("/api/v1/agents/plan-workflow", json={
        "goal": "Calculate 25 * 4 and summarize the statistics",
        "context": {},
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready_for_review"
    assert len(body["steps"]) == 2
    assert body["execution"] == {
        "submitted": False, "started": False, "approval_required": True
    }
    assert body["submit_endpoint"] == "/api/v1/agents/workflows"


def test_plan_workflow_endpoint_reports_missing_inputs():
    response = client.post("/api/v1/agents/plan-workflow", json={
        "goal": "Make a quiz",
        "context": {},
    })
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "needs_input"
    assert "topic" in body["missing_information"]
    assert body["submit_endpoint"] is None


def test_plan_workflow_endpoint_rejects_oversized_context():
    response = client.post("/api/v1/agents/plan-workflow", json={
        "goal": "Make a quiz",
        "context": {"source_material": "x" * 100_001},
    })
    assert response.status_code == 422
