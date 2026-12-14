"""Tests for deterministic, approval-first agent workflow planning."""
import pytest

from core.agent_workflow_planner import plan_workflow
from core.agent_executor import ALLOWED_WORKFLOW_TOOLS


def test_math_goal_creates_valid_local_plan_without_execution():
    plan = plan_workflow("Calculate 25 * 4")
    assert plan["status"] == "ready_for_review"
    assert plan["planner"]["provider"] == "local"
    assert plan["planner"]["uses_hosted_inference"] is False
    assert plan["steps"] == [{
        "action": "aurora.math.evaluate",
        "input": {"expression": "25 * 4"},
        "requires_approval": False,
        "explanation": "Evaluate the arithmetic expression using the safe math engine.",
    }]
    assert plan["execution"] == {
        "submitted": False, "started": False, "approval_required": True
    }
    assert all(step["action"] in ALLOWED_WORKFLOW_TOOLS for step in plan["steps"])


def test_math_summary_plan_references_previous_step():
    plan = plan_workflow("Calculate 25 * 4 and summarize the statistics")
    assert plan["status"] == "ready_for_review"
    assert [step["action"] for step in plan["steps"]] == [
        "aurora.math.evaluate", "aurora.math.summarize"
    ]
    assert plan["steps"][1]["input"] == {"values": [{"$ref": 1}]}


def test_education_plans_require_and_use_topic():
    missing = plan_workflow("Teach me")
    assert missing["status"] == "needs_input"
    assert "topic" in missing["missing_information"]
    ready = plan_workflow("Teach me photosynthesis")
    assert ready["status"] == "ready_for_review"
    assert ready["steps"][0]["action"] == "aurora.education.lesson"
    assert ready["steps"][0]["input"]["topic"] == "photosynthesis"


def test_quiz_uses_caller_context_and_limits():
    plan = plan_workflow("Make a quiz", {"topic": "fractions", "question_count": 8})
    assert plan["status"] == "ready_for_review"
    assert plan["steps"][0]["action"] == "aurora.education.quiz"
    assert plan["steps"][0]["input"]["question_count"] == 8


def test_support_and_business_plans_require_supplied_evidence():
    support = plan_workflow("Answer this customer support question")
    assert support["status"] == "needs_input"
    assert set(support["missing_information"]) == {"question", "knowledge"}
    support = plan_workflow("Answer this customer support question", {
        "question": "How do I reset my account?",
        "knowledge": [{"text": "Use the reset link on the sign-in page."}],
    })
    assert support["status"] == "ready_for_review"
    assert support["steps"][0]["action"] == "aurora.support.answer"

    business = plan_workflow("Analyze business metrics")
    assert business["status"] == "needs_input"
    business = plan_workflow("Analyze business metrics", {
        "metrics": [{"name": "sales", "current": 120, "previous": 100}]
    })
    assert business["status"] == "ready_for_review"
    assert business["steps"][0]["action"] == "aurora.business.metrics"


def test_unknown_goal_does_not_invent_tools_or_claim_execution():
    plan = plan_workflow("Book a flight and pay for it")
    assert plan["status"] == "needs_input"
    assert plan["steps"] == []
    assert plan["execution"]["submitted"] is False
    assert plan["limits"]["external_side_effects"] is False
    assert plan["limits"]["paid_inference"] is False


@pytest.mark.parametrize("goal", ["", "   ", "x" * 1001])
def test_invalid_goal_is_rejected(goal):
    with pytest.raises(ValueError):
        plan_workflow(goal)


def test_context_must_be_bounded_json_object():
    with pytest.raises(ValueError, match="JSON object"):
        plan_workflow("Make a quiz", ["not", "an", "object"])
    with pytest.raises(ValueError, match="100 KB"):
        plan_workflow("Make a quiz", {"source_material": "x" * 100_001})
