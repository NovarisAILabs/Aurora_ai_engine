"""Shared platform service tests: registry, jobs, providers, research and schemas."""
import hashlib
import json
from pathlib import Path

import pytest

from core.capabilities import capability_snapshot
from core.engine_registry import EngineRegistry
from core.jobs import JobStore
from core.provider_registry import provider_snapshot
from core.research_engine import ResearchUnavailable, _clean_result, configured_research_providers, search
from schemas import AsyncCreationRequest


def test_engine_registry_covers_all_seven_existing_engines():
    registry = EngineRegistry().load()
    assert set(registry.definitions) == {
        "spreadsheet", "presentation", "document", "design", "image", "video", "code"
    }
    assert set(registry.engines) | set(registry.unavailable) == set(registry.definitions)
    assert set(registry.engines) == set(registry.slots)
    assert all(item["output_type"] for item in registry.snapshot().values())


def test_capability_catalogue_reports_partial_research_until_provider_is_configured():
    snapshot = capability_snapshot(
        {"spreadsheet", "presentation", "document", "design", "image", "video", "code"},
        research_configured=False,
    )
    assert snapshot["capability_count"] == 15
    items = {item["id"]: item for item in snapshot["capabilities"]}
    assert items["research"]["status"] == "partial"
    assert items["research"]["configured"] is False
    assert items["agents"]["status"] == "partial"
    assert items["communication"]["status"] == "planned"


def test_job_store_scopes_job_access_and_persists_completed_artifact(tmp_path):
    output = tmp_path / "generated"
    output.mkdir()
    store = JobStore(tmp_path / "state" / "jobs.sqlite3", output, retention_hours=2)
    job_id = store.create("tenant:alpha", {"mode": "structured"}, "Workbook", "spreadsheet")
    assert store.get("tenant:beta", job_id) is None
    assert store.get("tenant:alpha", job_id)["state"] == "queued"
    payload = store.claim(job_id)
    assert payload == {"mode": "structured"}
    assert store.claim(job_id) is None

    artifact = output / "sample.xlsx"
    artifact.write_bytes(b"verified-test-artifact")
    store.complete(job_id, str(artifact), artifact.name, "application/octet-stream", artifact.stat().st_size,
                   "local-test", "generated", 18)
    record = store.get_download("tenant:alpha", job_id)
    assert record["result_path"] == str(artifact.resolve())
    assert store.usage("tenant:alpha")["completed"] == 1
    assert store.usage("tenant:beta")["completed"] == 0


def test_job_store_cancel_and_restart_recovery(tmp_path):
    output = tmp_path / "out"
    output.mkdir()
    store = JobStore(tmp_path / "jobs.sqlite3", output)
    queued = store.create("tenant", {"x": 1}, "Queued", "document")
    assert store.cancel("tenant", queued)
    assert store.get("tenant", queued)["state"] == "cancelled"

    running = store.create("tenant", {"x": 2}, "Running", "document")
    store.claim(running)
    assert store.fail_interrupted() == 1
    record = store.get("tenant", running)
    assert record["state"] == "failed"
    assert "server restarted" in record["error"]


def test_job_store_rejects_artifacts_outside_managed_directory(tmp_path):
    output = tmp_path / "out"
    output.mkdir()
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x")
    store = JobStore(tmp_path / "jobs.sqlite3", output)
    job_id = store.create("tenant", {}, "X", "code")
    store.claim(job_id)
    with pytest.raises(ValueError, match="outside"):
        store.complete(job_id, str(outside), "outside.bin", "application/octet-stream", 1, None, "generated", 1)


def test_research_adapter_normalizes_provider_specific_link_fields():
    result = _clean_result("serpapi", {
        "title": "Example source", "link": "https://Example.org/story?utm_source=search",
        "snippet": "A factual source summary.", "date": "2026-12-01",
    })
    assert result["url"].startswith("https://Example.org/story")
    assert result["canonical_url"] == "https://example.org/story"
    assert result["published_at"] == "2026-12-01"
    assert _clean_result("brave", {"title": "No URL"}) is None


def test_research_requires_at_least_one_configured_provider(monkeypatch):
    for name in ("TAVILY_API_KEY", "BRAVE_SEARCH_API_KEY", "SERPAPI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert configured_research_providers() == []
    with pytest.raises(ResearchUnavailable):
        search("AURORA platform API", max_results=5)


def test_provider_registry_never_returns_secret_values(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "do-not-leak-this")
    snapshot = provider_snapshot()
    serialized = json.dumps(snapshot)
    assert "do-not-leak-this" not in serialized
    assert snapshot["secrets_exposed"] is False
    assert any(item["id"] == "groq" and item["configured"] for item in snapshot["providers"])


def test_async_request_schema_enforces_single_and_workflow_shapes():
    single = AsyncCreationRequest(
        engine_type="code", mode="smart", prompt="Build a responsive portfolio"
    )
    assert single.job_type == "artifact"
    workflow = AsyncCreationRequest(
        job_type="workflow",
        tasks=[{"engine_type": "document", "title": "Brief", "data": {"sections": [{"heading": "Overview"}]}}],
    )
    assert len(workflow.tasks) == 1
    with pytest.raises(Exception):
        AsyncCreationRequest(engine_type="code", mode="smart", prompt=" ")
    with pytest.raises(Exception):
        AsyncCreationRequest(job_type="workflow", tasks=[])


def test_research_search_merges_duplicate_sources_across_providers(monkeypatch):
    from core import research_engine

    class FakeResponse:
        def __init__(self, body):
            self.body = body
        def raise_for_status(self):
            return None
        def json(self):
            return self.body

    monkeypatch.setenv("TAVILY_API_KEY", "test-tavily")
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-brave")
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)

    def fake_post(url, json, timeout):
        assert "api.tavily.com" in url
        return FakeResponse({"results": [{
            "title": "Primary source", "url": "https://example.org/report?from=tavily",
            "content": "Longer provider summary.", "score": 0.9, "published_date": "2026-12-01"
        }]})

    def fake_get(url, headers, params, timeout):
        assert "brave" in url
        return FakeResponse({"web": {"results": [{
            "title": "Primary source", "url": "https://example.org/report?from=brave",
            "description": "Short summary.", "age": "recent"
        }, {
            "title": "Second source", "url": "https://other.example/article",
            "description": "Another result."
        }]}})

    monkeypatch.setattr(research_engine.requests, "post", fake_post)
    monkeypatch.setattr(research_engine.requests, "get", fake_get)
    result = research_engine.search("AURORA platform architecture", max_results=5)
    assert result["source_count"] == 2
    primary = next(item for item in result["sources"] if "example.org/report" in item["url"])
    assert primary["providers"] == ["brave", "tavily"]
    assert primary["snippet"] == "Longer provider summary."
    assert result["providers_succeeded"] == ["brave", "tavily"]
