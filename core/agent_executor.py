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


def execute_agent_step(action: str, payload: dict[str, Any], context: dict[str, Any]) -> Any:
    """Execute one registered pure/internal operation; never evaluate user code."""
    if action not in ALLOWED_WORKFLOW_TOOLS:
        raise ValueError("This agent action is not enabled in the bounded execution registry.")
    resolved = _resolve_references(payload, context)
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
