"""Deterministic, offline acceptance checks for the AURORA platform."""
from __future__ import annotations
import time
from typing import Any, Callable
from core.capabilities import capability_snapshot
from core.math_api import evaluate_expression, summarize_values
from core.mcp_server import PROTOCOL_VERSION, handle_message

def _check_math() -> dict[str, Any]:
    evaluated = evaluate_expression("(12 + 8) / 4")
    summary = summarize_values([2, 4, 6])
    return {"passed": float(evaluated) == 5.0 and summary.get("count") == 3 and summary.get("mean") == 4,
            "details": {"expression": evaluated, "summary_count": summary.get("count")}}

def _check_mcp() -> dict[str, Any]:
    caps = {"capabilities": [], "capability_count": 0}
    init = handle_message({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":PROTOCOL_VERSION}}, capabilities=caps)
    listed = handle_message({"jsonrpc":"2.0","id":2,"method":"tools/list"}, capabilities=caps)
    ping = handle_message({"jsonrpc":"2.0","id":3,"method":"ping"}, capabilities=caps)
    names = {item.get("name") for item in (listed or {}).get("result",{}).get("tools",[])}
    required = {"aurora.capabilities","aurora.math.evaluate","aurora.agents.plan"}
    return {"passed": bool(init and init.get("result",{}).get("serverInfo")) and bool(ping and ping.get("result")=={}) and required.issubset(names),
            "details":{"protocol_version":(init or {}).get("result",{}).get("protocolVersion"),"tool_count":len(names),"required_tools_present":sorted(required & names)}}

def _check_capability_catalogue() -> dict[str, Any]:
    items = capability_snapshot({"spreadsheet","presentation","document","design","image","video","code"}).get("capabilities", [])
    ids = [item.get("id") for item in items]
    return {"passed":len(items)==16 and len(set(ids))==16 and all(item.get("status") in {"available","partial","planned","degraded"} for item in items),
            "details":{"capability_count":len(items),"unique_ids":len(set(ids))}}

CHECKS: dict[str, Callable[[], dict[str, Any]]] = {
    "math_contract":_check_math,
    "mcp_json_rpc_contract":_check_mcp,
    "capability_catalogue_contract":_check_capability_catalogue,
}

def run_evaluations(names: list[str] | None = None) -> dict[str, Any]:
    selected = list(dict.fromkeys(names or CHECKS.keys()))
    unknown = sorted(set(selected)-set(CHECKS))
    if unknown:
        raise ValueError("Unknown evaluation checks: " + ", ".join(unknown))
    results=[]
    started=time.monotonic()
    for name in selected:
        began=time.monotonic()
        try:
            outcome=CHECKS[name]()
            results.append({"name":name,"status":"passed" if outcome.get("passed") else "failed",
                            "duration_ms":int((time.monotonic()-began)*1000),"details":outcome.get("details",{})})
        except Exception as exc:
            results.append({"name":name,"status":"error","duration_ms":int((time.monotonic()-began)*1000),"error_type":type(exc).__name__})
    passed=sum(item["status"]=="passed" for item in results)
    return {"suite":"aurora-offline-platform-acceptance-v1","total":len(results),"passed":passed,
            "failed":len(results)-passed,"status":"passed" if passed==len(results) else "failed",
            "duration_ms":int((time.monotonic()-started)*1000),"results":results}
