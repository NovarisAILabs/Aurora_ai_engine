"""Stateless MCP-compatible JSON-RPC tool surface for AURORA.

Exposes only bounded, existing platform capabilities. No arbitrary shell,
filesystem, external-account, or unapproved paid-inference tools are exposed.
"""
from __future__ import annotations

from typing import Any

from core.math_api import evaluate_expression, summarize_values
from core.research_engine import search as research_search
from core.translation_engine import detect_language, translate_text
from core.learning_engine import build_lesson, build_quiz
from core.support_engine import answer_from_knowledge
from core.business_engine import analyze_metrics
from core.agent_runtime import plan_agent_task
from core.agent_planner import plan_agent_workflow

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "aurora-creation-engine", "version": "2.5.0"}

TOOLS: list[dict[str, Any]] = [
    {"name":"aurora.capabilities","description":"List live AURORA capability families and their honest availability status.","inputSchema":{"type":"object","properties":{},"additionalProperties":False}},
    {"name":"aurora.research.search","description":"Search configured research providers and return source records with provenance.","inputSchema":{"type":"object","properties":{"query":{"type":"string","minLength":1,"maxLength":500},"max_results":{"type":"integer","minimum":1,"maximum":20}},"required":["query"],"additionalProperties":False}},
    {"name":"aurora.translation.detect","description":"Detect the likely language of supplied text.","inputSchema":{"type":"object","properties":{"text":{"type":"string","minLength":3,"maxLength":20000}},"required":["text"],"additionalProperties":False}},
    {"name":"aurora.translation.translate","description":"Translate text using configured providers; source_language may be auto.","inputSchema":{"type":"object","properties":{"text":{"type":"string","minLength":1,"maxLength":20000},"target_language":{"type":"string","minLength":2,"maxLength":12},"source_language":{"type":"string","default":"auto"}},"required":["text","target_language"],"additionalProperties":False}},
    {"name":"aurora.math.evaluate","description":"Safely evaluate a supported mathematical expression.","inputSchema":{"type":"object","properties":{"expression":{"type":"string","minLength":1,"maxLength":500}},"required":["expression"],"additionalProperties":False}},
    {"name":"aurora.math.summarize","description":"Calculate descriptive statistics for supplied numeric values.","inputSchema":{"type":"object","properties":{"values":{"type":"array","items":{"type":"number"},"minItems":1,"maxItems":10000}},"required":["values"],"additionalProperties":False}},
    {"name":"aurora.education.lesson","description":"Create a structured lesson outline from a topic and optional supplied source material.","inputSchema":{"type":"object","properties":{"topic":{"type":"string","minLength":1,"maxLength":240},"level":{"type":"string","enum":["beginner","intermediate","advanced"]},"objectives":{"type":"array","items":{"type":"string"},"maxItems":8},"source_material":{"type":"string","maxLength":12000}},"required":["topic"],"additionalProperties":False}},
    {"name":"aurora.education.quiz","description":"Create practice questions from a topic and optional supplied source material.","inputSchema":{"type":"object","properties":{"topic":{"type":"string","minLength":1,"maxLength":240},"source_material":{"type":"string","maxLength":12000},"question_count":{"type":"integer","minimum":1,"maximum":20}},"required":["topic"],"additionalProperties":False}},
    {"name":"aurora.support.answer","description":"Answer using only caller-supplied knowledge records; abstains when evidence is insufficient.","inputSchema":{"type":"object","properties":{"question":{"type":"string","minLength":1,"maxLength":1000},"knowledge":{"type":"array","minItems":1,"maxItems":200,"items":{"type":"object"}},"max_sources":{"type":"integer","minimum":1,"maximum":5}},"required":["question","knowledge"],"additionalProperties":False}},
    {"name":"aurora.business.metrics","description":"Calculate changes from caller-supplied business metrics.","inputSchema":{"type":"object","properties":{"metrics":{"type":"array","minItems":1,"maxItems":500,"items":{"type":"object"}}},"required":["metrics"],"additionalProperties":False}},
    {"name":"aurora.agents.plan","description":"Plan a bounded internal workflow; does not execute arbitrary code or external side effects.","inputSchema":{"type":"object","properties":{"goal":{"type":"string","minLength":1,"maxLength":1000},"actions":{"type":"array","minItems":1,"maxItems":12,"items":{"type":"string"}}},"required":["goal","actions"],"additionalProperties":False}},
    {"name":"aurora.agents.plan_workflow","description":"Convert a goal and caller-supplied inputs into a validated bounded workflow proposal. Planning only; no execution.","inputSchema":{"type":"object","properties":{"goal":{"type":"string","minLength":1,"maxLength":1000},"inputs":{"type":"object"},"approval_checkpoints":{"type":"boolean"}},"required":["goal"],"additionalProperties":False}},
]


def _text_result(value: Any) -> dict[str, Any]:
    import json
    rendered = json.dumps(value, ensure_ascii=False, default=str)
    if len(rendered) > 100_000:
        rendered = rendered[:100_000] + "… [truncated]"
    return {"content":[{"type":"text","text":rendered}],"structuredContent":value,"isError":False}


def call_tool(name: str, args: dict[str, Any], *, capabilities: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    if name == "aurora.capabilities":
        result = capabilities
    elif name == "aurora.research.search":
        result = research_search(str(args.get("query","")), int(args.get("max_results",10)))
    elif name == "aurora.translation.detect":
        result = detect_language(str(args.get("text","")))
    elif name == "aurora.translation.translate":
        result = translate_text(str(args.get("text","")), str(args.get("target_language","")), str(args.get("source_language","auto")))
    elif name == "aurora.math.evaluate":
        result = evaluate_expression(str(args.get("expression","")))
    elif name == "aurora.math.summarize":
        result = summarize_values(args.get("values", []))
    elif name == "aurora.education.lesson":
        result = build_lesson(str(args.get("topic","")), str(args.get("level","beginner")), args.get("objectives", []), str(args.get("source_material","")))
    elif name == "aurora.education.quiz":
        result = build_quiz(str(args.get("topic","")), str(args.get("source_material","")), int(args.get("question_count",5)))
    elif name == "aurora.support.answer":
        result = answer_from_knowledge(str(args.get("question","")), args.get("knowledge", []), int(args.get("max_sources",3)))
    elif name == "aurora.business.metrics":
        result = analyze_metrics(args.get("metrics", []))
    elif name == "aurora.agents.plan":
        result = plan_agent_task(str(args.get("goal","")), args.get("actions", []))
    elif name == "aurora.agents.plan_workflow":
        result = plan_agent_workflow(str(args.get("goal","")), args.get("inputs") or {}, bool(args.get("approval_checkpoints", False)))
    else:
        raise KeyError(f"Unknown AURORA tool: {name}")
    return _text_result(result)


def handle_message(message: dict[str, Any], *, capabilities: dict[str, Any]) -> dict[str, Any] | None:
    """Handle a single stateless JSON-RPC/MCP message."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc":"2.0","id":message.get("id") if isinstance(message,dict) else None,"error":{"code":-32600,"message":"Invalid JSON-RPC request."}}
    method = message.get("method")
    request_id = message.get("id")
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc":"2.0","id":request_id,"result":{}}
    if method == "initialize":
        params = message.get("params") or {}
        requested = params.get("protocolVersion", PROTOCOL_VERSION) if isinstance(params,dict) else PROTOCOL_VERSION
        return {"jsonrpc":"2.0","id":request_id,"result":{
            "protocolVersion": requested if requested in {"2024-11-05","2025-03-26"} else PROTOCOL_VERSION,
            "capabilities":{"tools":{"listChanged":False}},
            "serverInfo":SERVER_INFO,
            "instructions":"AURORA exposes bounded creation, research, translation, math, education, support and planning tools. Paid inference and external side effects are not available through MCP tools."
        }}
    if method == "tools/list":
        return {"jsonrpc":"2.0","id":request_id,"result":{"tools":TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        try:
            if not isinstance(params,dict):
                raise ValueError("Tool call params must be an object.")
            return {"jsonrpc":"2.0","id":request_id,"result":call_tool(str(params.get("name","")),params.get("arguments") or {},capabilities=capabilities)}
        except KeyError as exc:
            return {"jsonrpc":"2.0","id":request_id,"result":{"content":[{"type":"text","text":str(exc)}],"isError":True}}
        except Exception as exc:
            return {"jsonrpc":"2.0","id":request_id,"result":{"content":[{"type":"text","text":str(exc)[:500] or "Tool execution failed."}],"isError":True}}
    if isinstance(method,str) and method.startswith("notifications/"):
        return None
    return {"jsonrpc":"2.0","id":request_id,"error":{"code":-32601,"message":"Method not found."}}
