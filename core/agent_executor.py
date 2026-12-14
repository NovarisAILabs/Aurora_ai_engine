"""Worker for bounded, resumable AURORA agent workflow steps."""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from core.mcp_server import call_tool

log = logging.getLogger("aurora.agent_worker")

ALLOWED_WORKFLOW_TOOLS = {
    "aurora.math.evaluate", "aurora.math.summarize",
    "aurora.education.lesson", "aurora.education.quiz",
    "aurora.business.metrics", "aurora.support.answer",
}


def _resolve_references(value: Any, context: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        if "$ref" in value and set(value).issubset({"$ref", "path"}):
            ref = str(value["$ref"])
            if ref not in context:
                raise ValueError(f"Step output reference {ref!r} is not available.")
            resolved = context[ref]
            path = value.get("path", [])
            if not isinstance(path, list) or len(path) > 8:
                raise ValueError("Step reference paths must be arrays of at most 8 items.")
            for part in path:
                if isinstance(resolved, dict) and isinstance(part, str) and part in resolved:
                    resolved = resolved[part]
                elif isinstance(resolved, list) and isinstance(part, int) and 0 <= part < len(resolved):
                    resolved = resolved[part]
                else:
                    raise ValueError(f"Step output path {path!r} could not be resolved.")
            return resolved
        return {key: _resolve_references(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_references(item, context) for item in value]
    return value


def _validate_tool_input(action: str, payload: dict[str, Any]) -> None:
    if not isinstance(payload, dict):
        raise ValueError("Agent tool input must be an object.")
    contracts = {
        "aurora.math.evaluate": ({"expression"}, {"expression"}),
        "aurora.math.summarize": ({"values"}, {"values"}),
        "aurora.education.lesson": ({"topic"}, {"topic","level","objectives","source_material"}),
        "aurora.education.quiz": ({"topic"}, {"topic","source_material","question_count"}),
        "aurora.business.metrics": ({"metrics"}, {"metrics"}),
        "aurora.support.answer": ({"question","knowledge"}, {"question","knowledge","max_sources"}),
    }
    required, allowed = contracts[action]
    if not required.issubset(payload) or not set(payload).issubset(allowed):
        raise ValueError("Agent tool input does not match the registered action contract.")
    if action == "aurora.math.evaluate":
        value = payload["expression"]
        if not isinstance(value, str) or not 1 <= len(value) <= 400:
            raise ValueError("Math expressions must contain 1-400 characters.")
    elif action == "aurora.math.summarize":
        values = payload["values"]
        if not isinstance(values, list) or not 1 <= len(values) <= 10000:
            raise ValueError("Math summaries require 1-10000 numeric values.")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
            raise ValueError("Math summary values must be numeric.")
    elif action == "aurora.education.lesson":
        if not isinstance(payload["topic"], str) or not 1 <= len(payload["topic"]) <= 240:
            raise ValueError("Lesson topics must contain 1-240 characters.")
        if payload.get("level", "beginner") not in {"beginner","intermediate","advanced"}:
            raise ValueError("Unsupported lesson level.")
        objectives = payload.get("objectives", [])
        if not isinstance(objectives, list) or len(objectives) > 8:
            raise ValueError("Lessons accept at most 8 objectives.")
        if len(str(payload.get("source_material", ""))) > 12000:
            raise ValueError("Lesson source material exceeds 12 KB.")
    elif action == "aurora.education.quiz":
        if not isinstance(payload["topic"], str) or not 1 <= len(payload["topic"]) <= 240:
            raise ValueError("Quiz topics must contain 1-240 characters.")
        if not 1 <= int(payload.get("question_count", 5)) <= 20:
            raise ValueError("Quiz question count must be between 1 and 20.")
        if len(str(payload.get("source_material", ""))) > 12000:
            raise ValueError("Quiz source material exceeds 12 KB.")
    elif action == "aurora.business.metrics":
        metrics = payload["metrics"]
        if not isinstance(metrics, list) or not 1 <= len(metrics) <= 500 or any(not isinstance(v, dict) for v in metrics):
            raise ValueError("Business metrics require 1-500 objects.")
    elif action == "aurora.support.answer":
        if not isinstance(payload["question"], str) or not 1 <= len(payload["question"]) <= 1000:
            raise ValueError("Support questions must contain 1-1000 characters.")
        knowledge = payload["knowledge"]
        if not isinstance(knowledge, list) or not 1 <= len(knowledge) <= 200 or any(not isinstance(v, dict) for v in knowledge):
            raise ValueError("Support knowledge requires 1-200 objects.")
        if not 1 <= int(payload.get("max_sources", 3)) <= 5:
            raise ValueError("Support max_sources must be between 1 and 5.")


def execute_agent_step(action: str, payload: dict[str, Any], context: dict[str, Any]) -> Any:
    """Execute one registered pure/internal operation; never evaluate user code."""
    if action not in ALLOWED_WORKFLOW_TOOLS:
        raise ValueError("This agent action is not enabled in the bounded execution registry.")
    resolved = _resolve_references(payload, context)
    _validate_tool_input(action, resolved)
    result = call_tool(action, resolved, capabilities={})
    if result.get("isError"):
        parts = result.get("content") or []
        message = parts[0].get("text", "Agent tool execution failed.") if parts else "Agent tool execution failed."
        raise ValueError(str(message)[:500])
    output = result.get("structuredContent")
    if output is None:
        raise ValueError("The internal tool returned no structured result.")
    return output


class AgentStepWorker:
    def __init__(self, store, concurrency: int = 2, lease_seconds: int = 120,
                 poll_seconds: float = 1.0, worker_id: str = "aurora-agent-worker"):
        self.store = store
        self.concurrency = max(1, min(8, int(concurrency)))
        self.lease_seconds = max(30, int(lease_seconds))
        self.poll_seconds = max(0.1, float(poll_seconds))
        self.worker_id = str(worker_id)[:120]
        self.stop_event = threading.Event()

    def stop(self):
        self.stop_event.set()

    def _run_claimed(self, item: dict[str, Any]):
        stopped = threading.Event()
        step_id, token = item["step_id"], item["lease_token"]

        def heartbeat_loop():
            while not stopped.wait(max(5, self.lease_seconds // 3)):
                try:
                    if not self.store.heartbeat_step(step_id, token, self.lease_seconds):
                        log.error("Lost agent step lease %s; stale result will not commit", step_id)
                        return
                except Exception:
                    log.exception("Agent step heartbeat failed for %s", step_id)
                    return

        heartbeat = threading.Thread(target=heartbeat_loop, name=f"aurora-agent-lease-{step_id[:8]}", daemon=True)
        heartbeat.start()
        try:
            output = execute_agent_step(item["action"], item["input"], item["context"])
            if not self.store.complete_step(step_id, token, output):
                log.warning("Agent step %s lost its lease before completion", step_id)
        except Exception as exc:
            log.exception("Agent step %s failed", step_id)
            self.store.fail_step(step_id, token, str(exc) or "Agent step failed.")
        finally:
            stopped.set()
            heartbeat.join(timeout=2)

    def run_forever(self):
        active = set()
        next_recovery = 0.0
        with ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="aurora-agent") as pool:
            while not self.stop_event.is_set() or active:
                active = {future for future in active if not future.done()}
                if time.monotonic() >= next_recovery:
                    try:
                        count = self.store.recover_expired_agent_steps()
                        if count:
                            log.warning("Failed %s expired agent step leases without replay", count)
                    except Exception:
                        log.exception("Agent lease recovery failed")
                    next_recovery = time.monotonic() + 5.0
                if not self.stop_event.is_set() and len(active) < self.concurrency:
                    try:
                        item = self.store.claim_next_step(self.worker_id, self.lease_seconds)
                    except Exception:
                        log.exception("Could not claim an agent workflow step")
                        item = None
                    if item is not None:
                        active.add(pool.submit(self._run_claimed, item))
                        continue
                self.stop_event.wait(self.poll_seconds)
