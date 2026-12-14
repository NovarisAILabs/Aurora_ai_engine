"""Deterministic, approval-first planner for AURORA's bounded agent workflows.

The planner intentionally uses local rules, not an implicit hosted LLM. It emits
only actions implemented by core.agent_executor and leaves missing user data as
explicit questions rather than inventing payloads.
"""
from __future__ import annotations

import re
from typing import Any

from core.agent_executor import ALLOWED_WORKFLOW_TOOLS, _validate_tool_input

_MAX_GOAL = 1000
_MAX_STEPS = 12

def _clean_topic(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip(" .?!,;:")

def _extract_math_expression(goal: str) -> str | None:
    match = re.search(r"(?:calculate|compute|evaluate|work out|what is|what's)\s+([-+0-9][-+0-9\s.+*/()%^×÷]*)", goal, re.I)
    if not match:
        return None
    candidate = match.group(1).strip().rstrip(".").replace("×", "*").replace("÷", "/")
    candidate = re.sub(r"\s+(?:and then|then|and summarize|and give me the statistics).*$", "", candidate, flags=re.I)
    if not candidate or len(candidate) > 400:
        return None
    # Only accept basic arithmetic characters; the executor validates the expression.
    if not re.fullmatch(r"[0-9\s.+*/()%^-]+", candidate):
        return None
    return candidate

def _extract_topic(goal: str, patterns: tuple[str, ...]) -> str | None:
    for pattern in patterns:
        match = re.search(pattern, goal, re.I)
        if match:
            topic = _clean_topic(match.group(1))
            if topic and len(topic) <= 240:
                return topic
    return None

def _validate_planned_payload(action: str, payload: dict[str, Any], ordinal: int) -> None:
    """Validate payload contracts while allowing references to earlier step outputs."""
    def replace_refs(value: Any) -> Any:
        if isinstance(value, list):
            return [replace_refs(item) for item in value]
        if isinstance(value, dict):
            if "$ref" in value:
                if set(value) - {"$ref", "path"}:
                    raise ValueError("Workflow references may contain only $ref and path.")
                ref = value.get("$ref")
                if isinstance(ref, bool) or not isinstance(ref, int) or ref < 1 or ref >= ordinal:
                    raise ValueError("Workflow references must point to an earlier step.")
                path = value.get("path", [])
                if not isinstance(path, list) or len(path) > 8 or any(
                    not isinstance(part, (str, int)) or isinstance(part, bool) for part in path
                ):
                    raise ValueError("Workflow reference paths must contain at most 8 string or integer parts.")
                return 0.0
            return {key: replace_refs(item) for key, item in value.items()}
        return value

    _validate_tool_input(action, replace_refs(payload))


def plan_workflow(goal: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create a validated workflow proposal; this function never executes it."""
    normalized = str(goal or "").strip()
    if not normalized or len(normalized) > _MAX_GOAL:
        raise ValueError("Agent goal must contain 1-1000 characters.")
    if not isinstance(context, (dict, type(None))):
        raise ValueError("Planner context must be a JSON object.")
    context = context or {}
    if len(str(context).encode("utf-8")) > 100_000:
        raise ValueError("Planner context exceeds the 100 KB limit.")

    steps: list[dict[str, Any]] = []
    missing: list[str] = []
    explanation = ""
    lowered = normalized.lower()

    expression = _extract_math_expression(normalized)
    if expression is not None:
        payload = {"expression": expression}
        _validate_tool_input("aurora.math.evaluate", payload)
        steps.append({"action":"aurora.math.evaluate","input":payload,"requires_approval":False,
                      "explanation":"Evaluate the arithmetic expression using the safe math engine."})
        if any(term in lowered for term in ("summarize", "summary", "statistics", "mean", "median", "standard deviation")):
            steps.append({"action":"aurora.math.summarize","input":{"values":[{"$ref":1}]},"requires_approval":False,
                          "explanation":"Summarize the numeric result returned by step 1."})
        explanation = "Recognized a mathematical task and mapped it to the safe math tools."

    elif any(term in lowered for term in ("quiz", "practice questions", "test me")):
        topic = _extract_topic(normalized, (r"(?:quiz|practice questions|test me)\s+(?:on|about|for)\s+(.+?)(?:[?.!]|$)", r"(?:quiz me on)\s+(.+?)(?:[?.!]|$)"))
        if not topic:
            topic = _clean_topic(str(context.get("topic", "")))
        if not topic:
            missing.append("topic")
        else:
            payload = {"topic":topic,"question_count":int(context.get("question_count",5))}
            if context.get("source_material"):
                payload["source_material"] = str(context["source_material"])
            _validate_tool_input("aurora.education.quiz", payload)
            steps.append({"action":"aurora.education.quiz","input":payload,"requires_approval":False,
                          "explanation":"Generate practice questions for the supplied topic."})
            explanation = "Recognized a quiz request and selected the education quiz tool."

    elif any(term in lowered for term in ("teach me", "lesson", "explain", "learn about")):
        topic = _extract_topic(normalized, (r"(?:teach me|lesson (?:on|about)|explain|learn about)\s+(.+?)(?:[?.!]|$)",))
        if not topic:
            topic = _clean_topic(str(context.get("topic", "")))
        if not topic:
            missing.append("topic")
        else:
            payload = {"topic":topic,"level":context.get("level","beginner")}
            if context.get("objectives"):
                payload["objectives"] = context["objectives"]
            if context.get("source_material"):
                payload["source_material"] = str(context["source_material"])
            _validate_tool_input("aurora.education.lesson", payload)
            steps.append({"action":"aurora.education.lesson","input":payload,"requires_approval":False,
                          "explanation":"Create a structured lesson outline for the requested topic."})
            explanation = "Recognized a learning request and selected the education lesson tool."

    elif "support" in lowered or "answer" in lowered or "customer question" in lowered:
        question = str(context.get("question") or "").strip()
        knowledge = context.get("knowledge")
        if not question:
            missing.append("question")
        if not isinstance(knowledge, list) or not knowledge:
            missing.append("knowledge")
        if not missing:
            payload = {"question":question,"knowledge":knowledge,"max_sources":int(context.get("max_sources",3))}
            _validate_tool_input("aurora.support.answer", payload)
            steps.append({"action":"aurora.support.answer","input":payload,"requires_approval":False,
                          "explanation":"Answer using only the knowledge records supplied by the caller."})
            explanation = "Selected the support-answer tool; its evidence is limited to caller-supplied knowledge."

    elif any(term in lowered for term in ("business metrics", "kpi", "metric analysis", "analyze metrics")):
        metrics = context.get("metrics")
        if not isinstance(metrics, list) or not metrics:
            missing.append("metrics")
        else:
            payload = {"metrics":metrics}
            _validate_tool_input("aurora.business.metrics", payload)
            steps.append({"action":"aurora.business.metrics","input":payload,"requires_approval":False,
                          "explanation":"Calculate KPI changes from the supplied figures."})
            explanation = "Selected the business metrics tool using caller-supplied figures."

    else:
        missing.append("a supported task and its required details")
        explanation = "The local planner could not safely map this goal to an enabled tool."

    if len(steps) > _MAX_STEPS:
        raise ValueError("Planned workflow exceeds the 12-step limit.")
    # Ensure every action is still in the live executor allowlist and every
    # payload passes the same contract the worker will enforce at execution.
    for ordinal, step in enumerate(steps, start=1):
        if step["action"] not in ALLOWED_WORKFLOW_TOOLS:
            raise ValueError("Planner selected an action that is not enabled for execution.")
        _validate_planned_payload(step["action"], step["input"], ordinal)

    status = "ready_for_review" if steps and not missing else "needs_input"
    return {
        "goal": normalized,
        "planner": {"name":"deterministic-rule-planner","version":"1.0","provider":"local","uses_hosted_inference":False},
        "status": status,
        "explanation": explanation,
        "steps": steps,
        "missing_information": missing,
        "execution": {"submitted":False,"started":False,"approval_required":True},
        "limits": {"max_steps":_MAX_STEPS,"allowed_actions":sorted(ALLOWED_WORKFLOW_TOOLS),
                   "arbitrary_code":False,"external_side_effects":False,"paid_inference":False},
        "submit_endpoint": "/api/v1/agents/workflows" if status == "ready_for_review" else None,
        "notice": "Planning only. No workflow was submitted or executed. Review the proposed steps, then explicitly submit and approve them."
    }
