"""Tests for deterministic AURORA agent workflow planning."""
import pytest

from core.agent_planner import plan_agent_workflow


def test_plans_lesson_then_quiz_with_dependency_and_checkpoint():
    result = plan_agent_workflow(
        "Teach me photosynthesis and make a quiz",
        approval_checkpoints=True,
    )
    assert result["status"] == "ready"
    assert result["execution"] == "not_started"
    assert result["approval_required"] is True
    assert result["planner"]["llm_used"] is False
    assert [step["action"] for step in result["steps"]] == [
        "aurora.education.lesson", "aurora.education.quiz"
    ]
    assert result["steps"][0]["input"]["topic"].lower() == "photosynthesis"
    assert result["steps"][1]["depends_on"] == [1]
    assert result["steps"][1]["requires_approval"] is True
    assert result["workflow"]["steps"][1]["requires_approval"] is True


def test_plans_math_expression_without_executing_it():
    result = plan_agent_workflow("Calculate (12 + 8) / 4")
    assert result["status"] == "ready"
    assert result["steps"][0]["action"] == "aurora.math.evaluate"
    assert result["steps"][0]["input"]["expression"] == "(12 + 8) / 4"
    assert result["execution"] == "not_started"


def test_asks_for_missing_math_expression():
    result = plan_agent_workflow("Calculate the answer")
    assert result["status"] == "needs_input"
    assert result["missing_inputs"] == ["expression"]
    assert result["steps"] == []


def test_plans_statistics_only_from_caller_supplied_values():
    result = plan_agent_workflow("Summarize these statistics", {"values": [2, 4, 6]})
    assert result["status"] == "ready"
    assert result["steps"][0]["action"] == "aurora.math.summarize"
    assert result["steps"][0]["input"]["values"] == [2, 4, 6]


def test_plans_business_metrics_from_supplied_data():
    metrics = [{"name": "sales", "current": 120, "previous": 100}]
    result = plan_agent_workflow("Analyze business metrics", {"metrics": metrics})
    assert result["status"] == "ready"
    assert result["steps"][0]["action"] == "aurora.business.metrics"
    assert result["steps"][0]["input"]["metrics"] == metrics


def test_support_plan_requires_grounding_records():
    result = plan_agent_workflow("Answer this support question")
    assert result["status"] == "needs_input"
    assert result["missing_inputs"] == ["question", "knowledge"]


def test_rejects_invalid_tool_input_instead_of_emitting_bad_plan():
    with pytest.raises(ValueError, match="registered action contract"):
        plan_agent_workflow("Teach algebra", {"topic": "Algebra", "level": "expert"})


def test_rejects_oversized_planner_input():
    with pytest.raises(ValueError, match="100 KB"):
        plan_agent_workflow("Teach algebra", {"source_material": "x" * 100_001})
