import pytest

from core.agent_runtime import plan_agent_task
from core.business_engine import analyze_metrics
from core.learning_engine import build_lesson, build_quiz
from core.support_engine import answer_from_knowledge


def test_lesson_scaffold_uses_supplied_material():
    result = build_lesson("Photosynthesis", "beginner", source_material="Plants use light energy to make sugars. Chlorophyll absorbs light.")
    assert result["source_material_used"] is True
    assert "Plants use light energy to make sugars." in result["lesson_outline"][1]["key_points"]


def test_quiz_never_fabricates_answer_key():
    result = build_quiz("Photosynthesis", "Photosynthesis converts light energy into chemical energy.", 3)
    assert result["question_count"] == 3
    assert result["answer_key_status"].startswith("No factual answer key")


def test_support_retrieval_is_grounded_and_abstains():
    knowledge = [{"title": "Returns policy", "content": "Customers can return unopened items within 30 days.", "url": "https://example.org/returns"}]
    answer = answer_from_knowledge("How many days to return unopened items?", knowledge)
    assert answer["grounded"] is True
    assert answer["sources"][0]["title"] == "Returns policy"
    abstain = answer_from_knowledge("How do I configure a satellite?", knowledge)
    assert abstain["grounded"] is False


def test_business_metrics_calculate_change_without_inventing_values():
    result = analyze_metrics([{"name": "monthly users", "current": 120, "previous": 100}])
    assert result["metrics"][0]["absolute_change"] == 20
    assert result["metrics"][0]["percentage_change"] == 20
    assert result["data_source"] == "caller_supplied"


def test_business_metrics_reject_non_finite_numbers():
    with pytest.raises(ValueError):
        analyze_metrics([{"name": "bad", "current": float("nan")} ])


def test_agent_plan_only_accepts_allowlisted_actions():
    result = plan_agent_task("Research and prepare a report", ["research_search", "create_document"])
    assert result["steps"][0]["status"] == "awaiting_approval"
    assert result["can_execute_arbitrary_code"] is False
    with pytest.raises(ValueError):
        plan_agent_task("Run shell", ["execute_shell"])
