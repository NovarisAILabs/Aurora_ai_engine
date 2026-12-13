"""Approval-aware task planner for bounded AURORA workflows.

This module plans supported internal actions only. It does not execute arbitrary
code, access external accounts, or perform irreversible side effects.
"""
from __future__ import annotations

from typing import Any

ALLOWED_ACTIONS = {"research_search", "translate_text", "create_document", "create_presentation", "create_spreadsheet", "analyze_metrics"}


def plan_agent_task(goal: str, requested_actions: list[str]) -> dict[str, Any]:
    normalized_goal = str(goal or "").strip()
    if not normalized_goal or len(normalized_goal) > 1000:
        raise ValueError("Agent goal must contain 1-1000 characters.")
    if not requested_actions or len(requested_actions) > 12:
        raise ValueError("Provide between 1 and 12 requested actions.")
    unknown = sorted(set(requested_actions) - ALLOWED_ACTIONS)
    if unknown:
        raise ValueError("Unsupported actions: " + ", ".join(unknown))
    steps = []
    for index, action in enumerate(requested_actions, start=1):
        steps.append({
            "step": index, "action": action,
            "requires_user_approval": action in {"research_search", "translate_text"},
            "status": "awaiting_approval" if action in {"research_search", "translate_text"} else "planned",
        })
    return {
        "goal": normalized_goal, "steps": steps,
        "execution_mode": "bounded_internal_workflow",
        "can_execute_arbitrary_code": False,
        "external_side_effects": "not_supported",
        "notice": "This endpoint creates a plan only. Use the existing workflow/job APIs for supported artifact execution; external account actions require a separately authorised connector and approval policy.",
    }
