"""Tests for semantic planner validation and provider failover."""
import json

from core.blueprint_validator import blueprint_issue
from core import ai_planner


def test_blueprint_validator_accepts_core_engine_shapes():
    valid = {
        "spreadsheet": {"rows": [{"category": "A", "value": 4}]},
        "presentation": {"slides": [{"title": "Overview", "bullets": ["Point"]}]},
        "document": {"sections": [{"heading": "Overview", "paragraphs": ["Text"]}]},
        "design": {"kind": "banner", "message": "Welcome"},
        "video": {"scenes": [{"prompt": "A sunrise"}]},
        "code": {"files": [{"path": "index.html", "content": "<h1>Hello</h1>"}]},
        "image": {"prompt": "A geometric landscape"},
    }
    for engine, data in valid.items():
        assert blueprint_issue(engine, data) is None


def test_blueprint_validator_rejects_incomplete_shapes():
    assert blueprint_issue("spreadsheet", {"rows": [{"category": "A", "value": "not numeric"}]})
    assert blueprint_issue("presentation", {"slides": [{"bullets": ["No title"]}]})
    assert blueprint_issue("document", {"sections": [{}]})
    assert blueprint_issue("design", {"kind": "banner", "message": ""})
    assert blueprint_issue("video", {"scenes": [{"narration": "No visual prompt"}]})
    assert blueprint_issue("code", {"files": [{"path": "main.py"}]})


def test_planner_fails_over_after_semantically_invalid_blueprint(monkeypatch):
    monkeypatch.setattr(
        ai_planner,
        "_call_groq",
        lambda *_: json.dumps({"title": "Bad plan", "data": {"rows": []}}),
    )
    monkeypatch.setattr(
        ai_planner,
        "_call_gemini",
        lambda *_: json.dumps({
            "title": "Good plan",
            "data": {"rows": [{"category": "A", "value": 10}]},
        }),
    )
    monkeypatch.setattr(
        ai_planner,
        "_call_pollinations_text",
        lambda *_: (_ for _ in ()).throw(AssertionError("Unexpected third-provider call")),
    )

    result = ai_planner.plan_blueprint("spreadsheet", "Create a small sales sheet")
    assert result is not None
    assert result["title"] == "Good plan"
    assert result["data"]["rows"][0]["value"] == 10
