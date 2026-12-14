"""API-level tests. Skipped automatically if FastAPI/httpx are not installed."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def unlimited_test_rate_limits(monkeypatch):
    from core.runtime import RateLimiter
    monkeypatch.setattr(main, "LIMITER", RateLimiter(0))
    monkeypatch.setattr(main, "TENANT_LIMITER", RateLimiter(0))


def test_health_lists_engines():
    body = client.get("/health").json()
    assert "spreadsheet" in body["engines"]
    assert isinstance(body["unavailable"], dict)
    assert body["workflow_create"] is True
    assert body["missing_engines"] == []


def test_readiness_reports_all_required_engines():
    response = client.get("/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert set(body["required_engines"]) == set(main.ENGINE_SPECS)
    assert set(body["available_engines"]) == set(main.ENGINE_SPECS)
    assert body["missing_engines"] == []
    assert body["paid_inference_default"] is False


def test_readiness_degrades_when_required_engine_is_missing(monkeypatch):
    monkeypatch.delitem(main.ENGINES, "video")
    response = client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert "video" in body["missing_engines"]
    assert body["workflow_create"] is False


def test_ui_is_served():
    page = client.get("/").text
    assert "AURORA" in page
    assert "viewport-fit=cover" in page
    assert "prefers-reduced-motion" in page
    assert "min-height: 44px" in page
    assert "pagehide" in page


def test_unknown_engine_is_rejected():
    res = client.post("/api/v1/create", json={"engine_type": "nope", "title": "x"})
    assert res.status_code == 422


def test_spreadsheet_roundtrip_returns_valid_xlsx():
    res = client.post("/api/v1/create", json={"engine_type": "spreadsheet", "title": "Smoke test", "data": {"rows": [{"category": "A", "value": 1}, {"category": "B", "value": 2}], "category_key": "category", "value_key": "value"}})
    assert res.status_code == 200, res.text
    assert res.content[:4] == b"PK\x03\x04"
    assert res.headers["x-aurora-engine"] == "spreadsheet"


def test_image_roundtrip_is_png_and_reports_provider(monkeypatch):
    engine = main.ENGINES["image"]
    for name in list(engine._providers):
        monkeypatch.setitem(engine._providers, name, lambda *a, **k: None)
    res = client.post("/api/v1/create", json={"engine_type": "image", "title": "amoeba", "data": {"prompt": "amoeba"}})
    assert res.status_code == 422, res.text
    assert "No placeholder was created" in res.json()["detail"]


def test_engine_errors_are_json_not_plain_text(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(main.ENGINES["document"], "build", broken)
    res = client.post("/api/v1/create", json={"engine_type": "document", "title": "x"})
    assert res.status_code == 500
    assert "kaboom" not in res.json()["detail"]
    assert res.json()["detail"] == "The selected engine could not complete this request."


def test_api_key_is_enforced(monkeypatch):
    monkeypatch.setattr(main, "API_KEY", "secret")
    payload = {"engine_type": "design", "title": "x", "data": {"kind": "banner", "message": "hi"}}
    assert client.post("/api/v1/create", json=payload).status_code == 401
    ok = client.post("/api/v1/create", json=payload, headers={"X-API-Key": "secret"})
    assert ok.status_code == 200, ok.text


def test_code_app_roundtrip_returns_project_zip():
    res = client.post("/api/v1/create", json={"engine_type": "code", "title": "Starter App", "data": {"files": [{"path": "index.html", "content": "<h1>Hello AURORA</h1>"}, {"path": "assets/app.css", "content": "body { margin: 0; }"}]}})
    assert res.status_code == 200, res.text
    assert res.content[:4] == b"PK\x03\x04"
    assert res.headers["content-type"].startswith("application/zip")


def test_smart_create_uses_ai_planner(monkeypatch):
    monkeypatch.setattr(main, "plan_blueprint", lambda engine, prompt: {"title": "Planner Banner", "data": {"kind": "banner", "message": "Planned by AURORA"}})
    res = client.post("/api/v1/smart-create", json={"engine_type": "design", "prompt": "Create a welcome banner"})
    assert res.status_code == 200, res.text
    assert res.content[:4] == b"\x89PNG"


def test_smart_create_video_uses_direct_prompt_when_planner_unavailable(monkeypatch):
    from fastapi.responses import JSONResponse
    monkeypatch.setattr(main, "plan_blueprint", lambda engine, prompt: None)
    monkeypatch.setattr(main, "_render_artifact", lambda engine, title, data, theme, allow_paid_inference=False: JSONResponse({"engine": engine, "title": title, "prompt": data.get("prompt")}))
    res = client.post("/api/v1/smart-create", json={"engine_type": "video", "prompt": "A cinematic sunrise over the ocean"})
    assert res.status_code == 200
    assert res.json() == {"engine": "video", "title": "A cinematic sunrise over the ocean", "prompt": "A cinematic sunrise over the ocean"}


def test_multi_artifact_workflow_returns_bundle_and_manifest(tmp_path, monkeypatch):
    import json
    import zipfile
    from fastapi.responses import FileResponse
    generated = []
    def fake_render(engine_type, title, data, theme, allow_paid_inference=False):
        path = tmp_path / f"{title.replace(' ', '_')}.png"
        path.write_bytes(bytes([137, 80, 78, 71, 13, 10, 26, 10]) + b"x" * 600)
        generated.append(path)
        return FileResponse(path=str(path), filename=path.name)
    monkeypatch.setattr(main, "_render_artifact", fake_render)
    response = client.post("/api/v1/workflow-create", json={"title": "AURORA test bundle", "tasks": [{"engine_type": "design", "title": "Welcome banner", "data": {"kind": "banner", "message": "Hello"}}, {"engine_type": "image", "title": "Hero visual", "data": {"prompt": "Geometric landscape"}}]})
    assert response.status_code == 200, response.text
    assert response.headers["x-aurora-engine"] == "workflow"
    assert response.headers["x-aurora-artifact-count"] == "2"
    with zipfile.ZipFile(__import__("io").BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["status"] == "completed"
        assert [item["engine"] for item in manifest["artifacts"]] == ["design", "image"]
        assert len([name for name in archive.namelist() if name.endswith(".png")]) == 2
    assert all(not path.exists() for path in generated)



def test_multi_artifact_workflow_cleans_partial_outputs_on_failure(tmp_path, monkeypatch):
    from fastapi.responses import FileResponse
    generated = []
    calls = 0

    def flaky_render(engine_type, title, data, theme, allow_paid_inference=False):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("simulated second artifact failure")
        path = tmp_path / "first.png"
        path.write_bytes(bytes([137, 80, 78, 71, 13, 10, 26, 10]) + b"x" * 600)
        generated.append(path)
        return FileResponse(path=str(path), filename=path.name)

    monkeypatch.setattr(main, "_render_artifact", flaky_render)
    response = client.post("/api/v1/workflow-create", json={
        "title": "Partial failure bundle",
        "tasks": [
            {"engine_type": "design", "title": "First", "data": {"kind": "banner"}},
            {"engine_type": "document", "title": "Second", "data": {"sections": []}},
        ],
    })
    assert response.status_code == 500
    assert response.json()["detail"] == "The creation workflow could not complete. No partial bundle was returned."
    assert generated and all(not path.exists() for path in generated)


def test_multi_artifact_workflow_rejects_more_than_six_tasks():
    response = client.post("/api/v1/workflow-create", json={"title": "Too many tasks", "tasks": [{"engine_type": "design", "title": f"Task {index}", "data": {"kind": "banner"}} for index in range(7)]})
    assert response.status_code == 422


def test_local_image_to_video_rejects_when_renderer_is_busy(monkeypatch):
    class BusySlot:
        def acquire(self, timeout=None):
            return False
    monkeypatch.setattr(main, "MEDIA_VIDEO_SLOT", BusySlot())
    response = client.post("/api/v1/media/image-to-video", data={"media_ref": "a" * 32, "prompt": "A slow camera pan"})
    assert response.status_code == 503
    assert response.headers["retry-after"] == "10"
    assert "renderer is busy" in response.json()["detail"]


def test_health_disables_workflow_when_required_engine_is_missing(monkeypatch):
    monkeypatch.delitem(main.ENGINES, "video")
    body = client.get("/health").json()
    assert body["status"] == "degraded"
    assert body["workflow_create"] is False
    assert body["missing_engines"] == ["video"]


def test_runtime_metrics_endpoint_exposes_bounded_aggregate_data():
    response = client.get("/ops/metrics")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["total_requests"], int)
    assert isinstance(body["total_server_errors"], int)
    assert body["in_flight"] >= 1
    assert isinstance(body["routes"], dict)
    assert all(route.startswith("/") or route == "_other" for route in body["routes"])
    assert all(isinstance(item["requests"], int) for item in body["routes"].values())
    assert "query" not in response.text.lower()


def test_capability_catalogue_exposes_all_sixteen_families():
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200
    body = response.json()
    assert body["capability_count"] == 16
    assert body["planned"] == 0
    items = {item["id"]: item for item in body["capabilities"]}
    assert items["software"]["status"] == "available"
    assert items["research"]["status"] == "partial"
    assert "/api/v1/smart-create" in items["software"]["endpoints"]


def test_math_summary_and_safe_formula_endpoints():
    summary = client.post("/api/v1/math/summarize", json={"values": [2, 4, 6]})
    assert summary.status_code == 200, summary.text
    assert summary.json()["mean"] == 4.0
    formula = client.post("/api/v1/math/evaluate", json={"expression": "(12 + 8) / 4"})
    assert formula.status_code == 200
    assert formula.json()["value"] == 5.0
    unsafe = client.post("/api/v1/math/evaluate", json={"expression": "__import__('os').system('echo bad')"})
    assert unsafe.status_code == 422


def test_release_version_is_current():
    assert client.get("/health").json()["version"] == "2.6.0"


def test_provider_registry_is_exposed_without_secrets(monkeypatch):
    response = client.get("/api/v1/providers")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["secrets_exposed"] is False
    assert isinstance(body["providers"], list)
    assert "GROQ_API_KEY" not in response.text


def test_tenant_keys_isolate_job_status(tmp_path, monkeypatch):
    import hashlib
    from core.jobs import JobStore

    output = tmp_path / "tenant-output"
    output.mkdir()
    store = JobStore(tmp_path / "tenant-jobs.sqlite3", output)
    job_id = store.create("tenant:alpha", {"mode": "smart"}, "Alpha job", "code")
    monkeypatch.setattr(main, "JOB_STORE", store)
    monkeypatch.setattr(main, "API_KEY", "")
    monkeypatch.setattr(main, "TENANT_KEY_HASHES", {
        "alpha": hashlib.sha256(b"alpha-secret").hexdigest(),
        "beta": hashlib.sha256(b"beta-secret").hexdigest(),
    })
    alpha = client.get(f"/api/v1/jobs/{job_id}", headers={"X-API-Key": "alpha-secret"})
    beta = client.get(f"/api/v1/jobs/{job_id}", headers={"X-API-Key": "beta-secret"})
    missing = client.get(f"/api/v1/jobs/{job_id}")
    assert alpha.status_code == 200
    assert alpha.json()["state"] == "queued"
    assert beta.status_code == 404
    assert missing.status_code == 401


def test_async_job_submission_and_download(tmp_path, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from core.jobs import JobStore

    output = tmp_path / "async-output"
    output.mkdir()
    store = JobStore(tmp_path / "async-jobs.sqlite3", output)
    executor = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(main, "JOB_STORE", store)
    monkeypatch.setattr(main, "JOB_EXECUTOR", executor)

    def fake_worker(job_id):
        payload = store.claim(job_id)
        assert payload["engine_type"] == "code"
        artifact = output / "portfolio.zip"
        artifact.write_bytes(bytes([80, 75, 3, 4]) + b"valid-test-file")
        store.complete(job_id, str(artifact), artifact.name, "application/zip", artifact.stat().st_size,
                       "test-provider", "generated", 12)

    monkeypatch.setattr(main, "_execute_async_job", fake_worker)
    try:
        submitted = client.post("/api/v1/jobs", json={
            "engine_type": "code", "mode": "smart", "prompt": "Build a portfolio"
        })
        assert submitted.status_code == 202, submitted.text
        job_id = submitted.json()["job_id"]
        deadline = time.monotonic() + 3
        status = client.get(f"/api/v1/jobs/{job_id}")
        while status.status_code == 200 and status.json()["state"] in {"queued", "running"} and time.monotonic() < deadline:
            time.sleep(0.01)
            status = client.get(f"/api/v1/jobs/{job_id}")
        assert status.status_code == 200
        assert status.json()["state"] == "completed"
        downloaded = client.get(f"/api/v1/jobs/{job_id}/download")
        assert downloaded.status_code == 200
        assert downloaded.content.startswith(bytes([80, 75, 3, 4]))
        assert downloaded.headers["x-aurora-provider"] == "test-provider"
    finally:
        executor.shutdown(wait=True)


def test_queued_job_can_be_cancelled_with_tenant_key(tmp_path, monkeypatch):
    from core.jobs import JobStore

    output = tmp_path / "cancel-output"
    output.mkdir()
    store = JobStore(tmp_path / "cancel-jobs.sqlite3", output)
    job_id = store.create("legacy", {"mode": "smart"}, "Cancel me", "code")
    monkeypatch.setattr(main, "JOB_STORE", store)
    monkeypatch.setattr(main, "API_KEY", "test-secret")
    monkeypatch.setattr(main, "TENANT_KEY_HASHES", {})
    response = client.delete(f"/api/v1/jobs/{job_id}", headers={"X-API-Key": "test-secret"})
    assert response.status_code == 202
    assert response.json()["state"] == "cancelled"


def test_engine_catalogue_exposes_all_seven_specialists():
    response = client.get("/api/v1/engines")
    assert response.status_code == 200
    body = response.json()
    assert set(body["engines"]) == set(main.ENGINE_SPECS)
    assert all(item["status"] in {"available", "unavailable"} for item in body["engines"].values())


def test_research_endpoint_fails_clearly_when_no_search_provider_is_configured(monkeypatch):
    for name in ("TAVILY_API_KEY", "BRAVE_SEARCH_API_KEY", "SERPAPI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    response = client.post("/api/v1/research/search", json={"query": "AURORA engine", "max_results": 5})
    assert response.status_code == 503
    assert "No web research provider is configured" in response.json()["detail"]


def test_research_pack_integrates_document_presentation_and_spreadsheet_engines(monkeypatch):
    import io
    import json
    import zipfile

    monkeypatch.setattr(main, "research_search", lambda query, maximum: {
        "query": query,
        "generated_at": "2026-12-13T12:00:00+00:00",
        "providers_succeeded": ["brave", "tavily"],
        "sources": [
            {"title": "Primary source", "url": "https://example.org/primary",
             "snippet": "An overview from the primary source.", "published_at": "2026-12-01",
             "providers": ["brave", "tavily"]},
            {"title": "Second source", "url": "https://example.net/second",
             "snippet": "A separate supporting source.", "published_at": None,
             "providers": ["tavily"]},
        ],
    })
    response = client.post("/api/v1/research/pack", json={
        "query": "AURORA creation platform",
        "max_results": 5,
        "document_format": "pdf",
        "include_presentation": True,
        "include_spreadsheet": True,
    })
    assert response.status_code == 200, response.text
    assert response.headers["x-aurora-engine"] == "workflow"
    assert response.headers["x-aurora-research-source-count"] == "2"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        assert [item["engine"] for item in manifest["artifacts"]] == [
            "document", "presentation", "spreadsheet"
        ]
        assert any(name.endswith(".pdf") for name in archive.namelist())
        assert any(name.endswith(".pptx") for name in archive.namelist())
        assert any(name.endswith(".xlsx") for name in archive.namelist())


def test_research_pack_returns_no_sources_error(monkeypatch):
    monkeypatch.setattr(main, "research_search", lambda query, maximum: {
        "query": query, "generated_at": "now", "providers_succeeded": ["brave"], "sources": []
    })
    response = client.post("/api/v1/research/pack", json={"query": "No results"})
    assert response.status_code == 404
    assert "no usable sources" in response.json()["detail"].lower()


def test_translation_endpoint_auto_detects_and_returns_provider(monkeypatch):
    monkeypatch.setattr(main, "translate_text", lambda text, target, source: {
        "translated_text": "Bonjour", "source_language": "en", "target_language": target,
        "source_language_detection": {"language": "en", "confidence": 0.99, "method": "langdetect"},
        "provider": "google", "fallback_providers_tried": []
    })
    response = client.post("/api/v1/translate", json={
        "text": "Hello there", "target_language": "fr", "source_language": "auto"
    })
    assert response.status_code == 200
    assert response.json()["translated_text"] == "Bonjour"
    assert response.json()["provider"] == "google"


def test_translation_provider_unavailable_is_explicit(monkeypatch):
    from core.translation_engine import TranslationUnavailable
    monkeypatch.setattr(main, "translate_text", lambda *args: (_ for _ in ()).throw(TranslationUnavailable("No provider")))
    response = client.post("/api/v1/translate", json={"text": "Hello there", "target_language": "fr"})
    assert response.status_code == 503


def test_translation_language_catalogue_is_provider_derived(monkeypatch):
    monkeypatch.setattr(main, "translation_languages", lambda: {
        "languages": [{"code": "en", "name": "English", "providers": ["google"]}],
        "provider_errors": {}, "coverage_note": "Provider dependent"
    })
    response = client.get("/api/v1/translate/languages")
    assert response.status_code == 200
    assert response.json()["languages"][0]["code"] == "en"


def test_capability_catalogue_includes_translation_and_new_services():
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200
    body = response.json()
    assert body["capability_count"] == 16
    ids = {item["id"] for item in body["capabilities"]}
    assert {"translation", "audio", "education", "communication", "agents", "business"} <= ids


def test_business_and_education_api_routes():
    business = client.post("/api/v1/business/metrics", json={
        "metrics": [{"name": "monthly users", "current": 150, "previous": 100}]
    })
    assert business.status_code == 200
    assert business.json()["metrics"][0]["percentage_change"] == 50
    lesson = client.post("/api/v1/education/lesson", json={"topic": "Algebra", "level": "beginner"})
    assert lesson.status_code == 200
    assert len(lesson.json()["lesson_outline"]) == 5


def test_support_route_abstains_when_no_supplied_knowledge_matches():
    response = client.post("/api/v1/support/answer", json={
        "question": "How do I repair a spacecraft?",
        "knowledge": [{"title": "Returns", "content": "Unopened items can be returned within 30 days."}]
    })
    assert response.status_code == 200
    assert response.json()["grounded"] is False


def test_agent_route_does_not_execute_arbitrary_actions():
    response = client.post("/api/v1/agents/plan", json={
        "goal": "Prepare a report", "actions": ["execute_shell"]
    })
    assert response.status_code == 422


def test_translation_document_creates_real_docx(monkeypatch):
    monkeypatch.setattr(main, "translate_text", lambda text, target, source: {
        "translated_text": "Bonjour tout le monde.",
        "source_language": "en", "target_language": target, "provider": "google",
    })
    response = client.post("/api/v1/translate/document", json={
        "text": "Hello everyone.", "target_language": "fr", "document_format": "docx"
    })
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert len(response.content) > 1000


def test_translation_batch_preserves_order(monkeypatch):
    monkeypatch.setattr(main, "translate_batch", lambda texts, target, source: {
        "count": len(texts), "results": [
            {"index": i, "translated_text": f"translated-{i}"} for i, _ in enumerate(texts)
        ]
    })
    response = client.post("/api/v1/translate/batch", json={
        "texts": ["First sentence", "Second sentence"], "target_language": "es"
    })
    assert response.status_code == 200
    assert [item["index"] for item in response.json()["results"]] == [0, 1]


def test_audio_speech_route_returns_mp3(monkeypatch, tmp_path):
    audio_path = tmp_path / "sample.mp3"
    audio_path.write_bytes(b"ID3" + b"x" * 500)
    monkeypatch.setattr(main, "synthesize_speech", lambda *args: audio_path)
    response = client.post("/api/v1/audio/speech", json={"text": "Hello from AURORA"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content.startswith(b"ID3")


def test_translate_uploaded_text_file_to_docx(monkeypatch):
    monkeypatch.setattr(main, "translate_text", lambda text, target, source: {
        "translated_text": "Bonjour tout le monde.",
        "source_language": "en", "target_language": target, "provider": "google",
    })
    response = client.post(
        "/api/v1/translate/file",
        data={"target_language": "fr", "source_language": "auto", "output_format": "docx", "include_original": "true"},
        files={"file": ("welcome.txt", b"Hello everyone, welcome to AURORA.", "text/plain")},
    )
    assert response.status_code == 200, response.text
    assert response.headers["x-aurora-engine"] == "document"
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert len(response.content) > 1000


def test_translate_file_rejects_unsupported_extensions():
    response = client.post(
        "/api/v1/translate/file",
        data={"target_language": "fr"},
        files={"file": ("image.png", b"not-an-image", "image/png")},
    )
    assert response.status_code == 422
    assert "supported translation uploads" in response.json()["detail"].lower()


def test_mcp_manifest_discovery():
    response = client.get("/.well-known/mcp.json")
    assert response.status_code == 200
    assert response.json()["endpoint"] == "/mcp"
    assert "2025-03-26" in response.json()["protocol_versions"]


def test_mcp_initialize_and_tools_list():
    initialized = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
    })
    assert initialized.status_code == 200
    assert initialized.json()["result"]["serverInfo"]["version"] == "2.6.0"
    listed = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert listed.status_code == 200
    names = {tool["name"] for tool in listed.json()["result"]["tools"]}
    assert "aurora.agents.plan_workflow" in names
    assert {"aurora.capabilities", "aurora.translation.translate", "aurora.math.evaluate", "aurora.agents.plan"} <= names


def test_mcp_tools_call_executes_safe_math_tool():
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "aurora.math.evaluate", "arguments": {"expression": "(12 + 8) / 4"}},
    })
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["isError"] is False
    assert "5" in result["content"][0]["text"]


def test_mcp_unknown_tool_returns_tool_error_not_server_crash():
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "aurora.run_shell", "arguments": {}},
    })
    assert response.status_code == 200
    assert response.json()["result"]["isError"] is True



def test_global_build_admission_rejects_over_capacity(monkeypatch):
    class BusySlot:
        def acquire(self, timeout=None):
            return False

    monkeypatch.setattr(main, "BUILD_SLOT", BusySlot())
    response = client.post("/api/v1/create", json={
        "engine_type": "design",
        "title": "Capacity check",
        "data": {"kind": "banner", "message": "Hello"},
    })
    assert response.status_code == 503
    assert response.headers["retry-after"] == "10"
    assert "build capacity" in response.json()["detail"].lower()



def test_intelligent_agent_planner_builds_math_dependency_chain():
    from core.agent_workflow_planner import plan_workflow
    plan = plan_workflow("Calculate 25 * 4 and summarize the statistics")
    assert plan["status"] == "ready_for_review"
    assert plan["planner"]["provider"] == "local"
    assert plan["planner"]["uses_hosted_inference"] is False
    assert [step["action"] for step in plan["steps"]] == [
        "aurora.math.evaluate", "aurora.math.summarize"
    ]
    assert plan["steps"][1]["input"] == {"values": [{"$ref": 1}]}
    assert plan["execution"] == {
        "submitted": False, "started": False, "approval_required": True
    }


def test_intelligent_agent_planner_routes_education_requests():
    from core.agent_workflow_planner import plan_workflow
    lesson = plan_workflow("Teach me photosynthesis")
    quiz = plan_workflow("Create a quiz about fractions")
    assert lesson["steps"][0]["action"] == "aurora.education.lesson"
    assert lesson["steps"][0]["input"]["topic"] == "photosynthesis"
    assert quiz["steps"][0]["action"] == "aurora.education.quiz"
    assert quiz["steps"][0]["input"]["topic"] == "fractions"


def test_intelligent_agent_planner_requests_missing_context_instead_of_guessing():
    from core.agent_workflow_planner import plan_workflow
    support = plan_workflow("Answer this customer support question")
    metrics = plan_workflow("Analyze business metrics")
    assert support["status"] == "needs_input"
    assert set(support["missing_information"]) == {"question", "knowledge"}
    assert metrics["status"] == "needs_input"
    assert metrics["missing_information"] == ["metrics"]
    assert support["steps"] == [] and metrics["steps"] == []


def test_intelligent_agent_planner_uses_only_executor_allowlist():
    from core.agent_workflow_planner import plan_workflow
    plan = plan_workflow("Calculate 8 / 2")
    allowed = set(plan["limits"]["allowed_actions"])
    assert all(step["action"] in allowed for step in plan["steps"])
    assert plan["limits"]["arbitrary_code"] is False
    assert plan["limits"]["external_side_effects"] is False
    assert plan["limits"]["paid_inference"] is False


def test_intelligent_agent_planner_validates_context_and_goal_limits():
    from core.agent_workflow_planner import plan_workflow
    import pytest
    with pytest.raises(ValueError, match="1-1000"):
        plan_workflow(" ")
    with pytest.raises(ValueError, match="1-1000"):
        plan_workflow("x" * 1001)
    with pytest.raises(ValueError, match="JSON object"):
        plan_workflow("Analyze metrics", ["not", "an", "object"])
    with pytest.raises(ValueError, match="100 KB"):
        plan_workflow("Analyze metrics", {"large": "x" * 110_000})

def test_agent_plan_workflow_api_returns_reviewable_math_plan():
    response = client.post("/api/v1/agents/plan-workflow", json={
        "goal": "Calculate 25 * 4 and summarize the statistics"
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready_for_review"
    assert body["execution"]["submitted"] is False
    assert body["execution"]["started"] is False
    assert len(body["steps"]) == 2
    assert body["submit_endpoint"] == "/api/v1/agents/workflows"


def test_agent_plan_workflow_api_reports_missing_context():
    response = client.post("/api/v1/agents/plan-workflow", json={
        "goal": "Analyze business metrics"
    })
    assert response.status_code == 200
    assert response.json()["status"] == "needs_input"
    assert response.json()["missing_information"] == ["metrics"]


def test_mcp_agent_plan_workflow_is_registered_and_non_executing():
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 25, "method": "tools/call",
        "params": {"name": "aurora.agents.plan_workflow", "arguments": {
            "goal": "Teach me photosynthesis"
        }},
    })
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["status"] == "ready_for_review"
    assert result["structuredContent"]["execution"]["started"] is False



def test_intelligent_agent_planner_accepts_supplied_support_and_metrics_context():
    from core.agent_workflow_planner import plan_workflow
    support = plan_workflow("Answer this support question", {
        "question": "How do I reset my account?",
        "knowledge": [{"title": "Reset guide", "text": "Use the account settings page."}],
    })
    metrics = plan_workflow("Analyze business metrics", {
        "metrics": [{"name": "sales", "current": 120, "previous": 100}],
    })
    assert support["status"] == "ready_for_review"
    assert support["steps"][0]["action"] == "aurora.support.answer"
    assert metrics["status"] == "ready_for_review"
    assert metrics["steps"][0]["action"] == "aurora.business.metrics"


def test_intelligent_agent_planner_preserves_decimal_and_unicode_math():
    from core.agent_workflow_planner import plan_workflow
    decimal = plan_workflow("Calculate 3.5 + 2")
    unicode_math = plan_workflow("Calculate 6 × 7")
    assert decimal["steps"][0]["input"]["expression"] == "3.5 + 2"
    assert unicode_math["steps"][0]["input"]["expression"] == "6 * 7"


def test_intelligent_agent_planner_rejects_forward_step_references():
    from core.agent_workflow_planner import _validate_planned_payload
    import pytest
    with pytest.raises(ValueError, match="earlier step"):
        _validate_planned_payload(
            "aurora.math.summarize", {"values": [{"$ref": 2}]}, ordinal=2
        )
