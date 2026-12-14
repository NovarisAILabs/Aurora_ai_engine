"""Deterministic, inspectable planner for the bounded AURORA agent executor.

No model or external provider is called. Plans are emitted only when required
inputs are present and are validated against the executor's registered contracts.
"""
from __future__ import annotations

import re
from typing import Any

MAX_STEPS = 12


def _topic_from_goal(goal: str) -> str:
    text = re.sub(r"^(please\s+)?(teach|explain|create|make|prepare|generate|build|give)\s+(me\s+)?", "", goal, flags=re.I)
    text = re.sub(r"\b(a lesson|lesson|a quiz|quiz|test me|practice questions|questions)\b", " ", text, flags=re.I)
    text = re.sub(r"\babout\b|\bon\b", " ", text, flags=re.I)
    text = re.sub(r"\s+(and|then)\s+(make|create|give|prepare)?\s*(me\s+)?(a\s+)?(quiz|test|questions).*$", "", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" .?!,")


def _expression_from_goal(goal: str) -> str | None:
    match = re.search(r"(?:calculate|compute|evaluate|solve)\s+([0-9().+*/%\-\s]{1,400})", goal, re.I)
    if not match:
        return None
    return match.group(1).strip().rstrip("?.!,; ") or None


def _step(action: str, payload: dict[str, Any], description: str,
          ordinal: int, depends_on: list[int] | None = None,
          requires_approval: bool = False) -> dict[str, Any]:
    # Lazy import avoids a module cycle: the MCP server also exposes this planner.
    from core.agent_executor import ALLOWED_WORKFLOW_TOOLS, _validate_tool_input
    if action not in ALLOWED_WORKFLOW_TOOLS:
        raise ValueError("Planner selected an action outside the registered executor.")
    _validate_tool_input(action, payload)
    return {"ordinal": ordinal, "action": action, "input": payload,
            "description": description, "depends_on": depends_on or [],
            "requires_approval": requires_approval}


def plan_agent_workflow(goal: str, inputs: dict[str, Any] | None = None,
                        approval_checkpoints: bool = False) -> dict[str, Any]:
    """Create a validated workflow proposal. This function never executes it."""
    normalized = str(goal or "").strip()
    if not normalized or len(normalized) > 1000:
        raise ValueError("Agent goal must contain 1-1000 characters.")
    supplied = inputs or {}
    if not isinstance(supplied, dict):
        raise ValueError("Planner inputs must be a JSON object.")
    if len(str(supplied).encode("utf-8")) > 100_000:
        raise ValueError("Planner inputs exceed the 100 KB limit.")

    text = normalized.lower()
    steps: list[dict[str, Any]] = []
    topic = str(supplied.get("topic") or _topic_from_goal(normalized)).strip()
    wants_lesson = any(word in text for word in ("teach", "explain", "lesson", "learn", "study"))
    wants_quiz = any(word in text for word in ("quiz", "test me", "practice questions", "questions"))

    if wants_lesson or wants_quiz:
        if not topic or len(topic) > 240:
            return _needs_input(normalized, ["topic"], "What topic should the lesson or quiz cover?")
        if wants_lesson:
            lesson_input = {"topic": topic, "level": supplied.get("level", "beginner"),
                            "objectives": supplied.get("objectives", []),
                            "source_material": supplied.get("source_material", "")}
            steps.append(_step("aurora.education.lesson", lesson_input,
                               "Create a structured lesson from the supplied topic and optional source material.", 1))
        if wants_quiz:
            quiz_input = {"topic": topic, "source_material": supplied.get("source_material", ""),
                          "question_count": supplied.get("question_count", 5)}
            steps.append(_step("aurora.education.quiz", quiz_input,
                               "Create practice questions for the same topic.", len(steps) + 1,
                               depends_on=[1] if wants_lesson else [],
                               requires_approval=bool(approval_checkpoints and wants_lesson)))

    elif any(word in text for word in ("calculate", "compute", "evaluate", "solve")):
        expression = supplied.get("expression") or _expression_from_goal(normalized)
        if not expression:
            return _needs_input(normalized, ["expression"], "What exact mathematical expression should AURORA calculate?")
        steps.append(_step("aurora.math.evaluate", {"expression": str(expression)},
                           "Evaluate the requested mathematical expression.", 1))

    elif isinstance(supplied.get("values"), list) and any(word in text for word in ("summarize", "summary", "statistics", "average", "mean")):
        steps.append(_step("aurora.math.summarize", {"values": supplied["values"]},
                           "Calculate descriptive statistics from the supplied values.", 1))

    elif isinstance(supplied.get("metrics"), list) and any(word in text for word in ("business", "metric", "kpi", "performance", "revenue")):
        steps.append(_step("aurora.business.metrics", {"metrics": supplied["metrics"]},
                           "Analyze the supplied business metrics and calculate changes.", 1))

    elif supplied.get("knowledge") and supplied.get("question"):
        steps.append(_step("aurora.support.answer", {
            "question": str(supplied["question"]), "knowledge": supplied["knowledge"],
            "max_sources": supplied.get("max_sources", 3)},
            "Answer only from supplied knowledge and abstain when evidence is insufficient.", 1))

    if not steps:
        if any(word in text for word in ("summarize", "summary", "statistics", "average", "mean")):
            missing = ["values"]
        elif any(word in text for word in ("business", "metric", "kpi", "performance", "revenue")):
            missing = ["metrics"]
        elif any(word in text for word in ("support", "answer", "policy", "knowledge")):
            missing = ["question", "knowledge"]
        else:
            missing = ["a supported task and its required input"]
        return _needs_input(normalized, missing, "Please provide the missing input so I can build a valid workflow.")

    if len(steps) > MAX_STEPS:
        raise ValueError("Planned workflows cannot exceed 12 steps.")
    workflow_steps = [{"action": item["action"], "input": item["input"],
                       "requires_approval": item["requires_approval"]} for item in steps]
    return {
        "status": "ready", "goal": normalized, "steps": steps,
        "workflow": {"goal": normalized, "steps": workflow_steps},
        "planner": {"name": "aurora-deterministic-planner", "mode": "rules",
                    "provider": "local", "llm_used": False},
        "execution": "not_started", "approval_required": True,
        "notice": "Plan only. Submit the workflow separately, review it, and explicitly approve it before execution.",
    }


def _needs_input(goal: str, missing: list[str], question: str) -> dict[str, Any]:
    return {"status": "needs_input", "goal": goal, "steps": [],
            "missing_inputs": missing, "question": question,
            "planner": {"name": "aurora-deterministic-planner", "mode": "rules",
                        "provider": "local", "llm_used": False},
            "execution": "not_started"}
