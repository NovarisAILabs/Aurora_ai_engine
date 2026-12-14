"""Deterministic, inspectable planner for the bounded AURORA agent executor.

The planner never calls an LLM or external provider. It only emits workflows
whose inputs can be grounded in the request, and validates every action against
the exact same contracts used by the execution worker.
"""
from __future__ import annotations

import re
from typing import Any

from core.agent_executor import ALLOWED_WORKFLOW_TOOLS, _validate_tool_input

MAX_STEPS = 12


def _expression_from_goal(goal: str) -> str | None:
    # Extract a conservative arithmetic expression; the math engine remains the
    # authority on which syntax is actually safe and supported.
    match = re.search(r"(?:calculate|compute|evaluate|solve)\\s+([0-9().+*/%\\-\\s]{1,400})", goal, re.I)
    if not match:
        return None
    expression = match.group(1).strip().rstrip("?.!,; ")
    return expression or None


def _step(action: str, payload: dict[str, Any], description: str,
          ordinal: int, depends_on: list[int] | None = None,
          requires_approval: bool = False) -> dict[str, Any]:
    if action not in ALLOWED_WORKFLOW_TOOLS:
        raise ValueError("Planner selected an action outside the registered executor.")
    _validate_tool_input(action, payload)
    return {
        "ordinal": ordinal,
        "action": action,
        "input": payload,
        "description": description,
        "depends_on": depends_on or [],
        "requires_approval": requires_approval,
    }


def plan_agent_workflow(goal: str, inputs: dict[str, Any] | None = None,
                        approval_checkpoints: bool = False) -> dict[str, Any]:
    """Create a validated, non-executing workflow proposal from a user goal."""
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
    topic = supplied.get("topic")
    if not topic:
        topic = re.sub(
            r"\\b(please|teach|explain|create|make|prepare|generate|build|a|an|the|lesson|quiz|test|questions|about|on|for|me)\\b",
            " ", normalized, flags=re.I,
        )
        topic = re.sub(r"\\s+", " ", topic).strip(" .?!")
    topic = str(topic or "").strip()

    wants_lesson = any(word in text for word in ("teach", "explain", "lesson", "learn", "study"))
    wants_quiz = any(word in text for word in ("quiz", "test me", "practice questions", "questions"))
    if wants_lesson or wants_quiz:
        if not topic or len(topic) > 240:
            return {
                "status": "needs_input", "goal": normalized, "steps": [],
                "missing_inputs": ["topic"],
                "question": "What topic should the lesson or quiz cover?",
                "planner": {"name": "aurora-deterministic-planner", "mode": "rules", "provider": "local"},
                "execution": "not_started",
            }
        if wants_lesson:
            steps.append(_step(
                "aurora.education.lesson",
                {"topic": topic, "level": supplied.get("level", "beginner"),
                 "objectives": supplied.get("objectives", []),
                 "source_material": supplied.get("source_material", "")},
                "Create a structured lesson using the supplied topic and optional source material.",
                len(steps) + 1,
            ))
        if wants_quiz:
            steps.append(_step(
                "aurora.education.quiz",
                {"topic": topic, "source_material": supplied.get("source_material", ""),
                 "question_count": supplied.get("question_count", 5)},
                "Create practice questions for the same topic.",
                len(steps) + 1,
                depends_on=[1] if wants_lesson else [],
                requires_approval=bool(approval_checkpoints and wants_lesson),
            ))

    elif "aurora.math.evaluate" in supplied.get("action", ""):
        payload = supplied.get("payload", {})
        steps.append(_step("aurora.math.evaluate", payload, "Evaluate the supplied expression safely.", 1))
    elif any(word in text for word in ("calculate", "compute", "evaluate", "solve")):
        expression = supplied.get("expression") or _expression_from_goal(normalized)
        if not expression:
            return {
                "status": "needs_input", "goal": normalized, "steps": [],
                "missing_inputs": ["expression"],
                "question": "What exact mathematical expression should AURORA calculate?",
                "planner": {"name": "aurora-deterministic-planner", "mode": "rules", "provider": "local"},
                "execution": "not_started",
            }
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
            "question": str(supplied["question"]),
            "knowledge": supplied["knowledge"],
            "max_sources": supplied.get("max_sources", 3),
        }, "Answer using only the supplied knowledge records; abstain if evidence is insufficient.", 1))

    if not steps:
        missing = []
        if any(word in text for word in ("summarize", "summary", "statistics", "average", "mean")):
            missing = ["values"]
        elif any(word in text for word in ("business", "metric", "kpi", "performance", "revenue")):
            missing = ["metrics"]
        elif any(word in text for word in ("support", "answer", "policy", "knowledge")):
            missing = ["question", "knowledge"]
        else:
            missing = ["a supported task and its required input"]
        return {
            "status": "needs_input", "goal": normalized, "steps": [],
            "missing_inputs": missing,
            "question": "Please provide the missing input so I can build a valid workflow.",
            "planner": {"name": "aurora-deterministic-planner", "mode": "rules", "provider": "local"},
            "execution": "not_started",
        }

    if len(steps) > MAX_STEPS:
        raise ValueError("Planned workflows cannot exceed 12 steps.")
    return {
        "status": "ready",
        "goal": normalized,
        "steps": steps,
        "workflow": {
            "goal": normalized,
            "steps": [
                {"action": item["action"], "input": item["input"],
                 "requires_approval": item["requires_approval"]}
                for item in steps
            ],
        },
        "planner": {
            "name": "aurora-deterministic-planner",
            "mode": "rules",
            "provider": "local",
            "llm_used": False,
        },
        "execution": "not_started",
        "approval_required": True,
        "notice": "This is a validated plan only. Submit the workflow separately, review it, and explicitly approve it before any step can run.",
    }
