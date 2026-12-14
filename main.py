"""AURORA Creation Engine - FastAPI entry point and Creation Orchestrator.

Configuration (all optional, via environment variables):

    AURORA_OUTPUT_DIR         where files are staged before download (falls back to the
                              system temp dir if not writable)
    AURORA_API_KEY            optional single shared key accepted in header ``X-API-Key``
    AURORA_TENANT_API_KEYS_JSON tenant_id -> SHA-256(API-key) JSON map for independent clients
    AURORA_JOB_WORKERS         local async worker threads (default 2)
    AURORA_JOB_RETENTION_HOURS generated job artifacts retained for 24 hours by default
    AURORA_STATE_DIR           persistent path for the SQLite job database
    AURORA_RATE_LIMIT         requests per minute per client IP (default 20, 0 = off)
    AURORA_CORS_ORIGINS       comma separated origins (default "*")
    AURORA_RETENTION_MINUTES  stale staged files are purged at startup (default 60)
    AURORA_IMAGE_PROVIDERS    provider order, e.g. "huggingface,pollinations"
    HF_TOKEN                  enables the Hugging Face FLUX image provider
    FAL_API_KEY / FAL_KEY     enables optional hosted GPU image/video inference
    GROQ_API_KEY              enables the Groq planner provider
    GEMINI_API_KEY            enables the Gemini planner provider
    LOG_LEVEL                 default INFO
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import shutil
import zipfile
from concurrent.futures import ThreadPoolExecutor
import hashlib
import threading
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, model_validator
from starlette.background import BackgroundTask

from core.ai_planner import plan_blueprint
from core.capabilities import capability_snapshot
from core.evaluation import run_evaluations
from core.platform_readiness import platform_readiness
from core.mcp_server import TOOLS as MCP_TOOLS, handle_message as handle_mcp_message
from core.jobs import JobStore
from core.postgres_jobs import PostgresJobStore
from core.object_storage import S3ArtifactStore
from core.agent_approvals import AgentApprovalStore
from core.webhooks import WebhookStore, deliver_one
from core.postgres_webhooks import PostgresWebhookStore
from core.postgres_agent_workflows import PostgresWorkflowAgentStore
from core.engine_registry import EngineRegistry
from core.provider_registry import provider_snapshot
from core.research_engine import ResearchProviderError, ResearchUnavailable, configured_research_providers, search as research_search
from core.math_api import MathFormulaRequest, MathSummaryRequest, evaluate_expression, summarize_values
from core.translation_engine import (
    TranslationProviderError, TranslationUnavailable, configured_translation_providers,
    detect_language, extract_document_text, list_languages as translation_languages, translate_batch, translate_text,
)
from core.learning_engine import build_lesson, build_quiz
from core.support_engine import answer_from_knowledge
from core.business_engine import analyze_metrics
from core.agent_runtime import plan_agent_task
from core.agent_workflow_planner import plan_workflow
from core.audio_engine import synthesize_speech
from core.media_intelligence import inspect_media, resolve_media_ref, store_media
from core.observability import RUNTIME_METRICS
from core.runtime import (
    RateLimiter,
    env_int,
    make_slug,
    purge_stale,
    resolve_output_dir,
    safe_unlink,
)
from core.validator import ValidationError, Validator
from schemas import (
    AgentPlanRequest, AgentWorkflowPlanRequest, AsyncCreationRequest, BusinessMetricsRequest, CreationRequest,
    AgentTaskSubmissionRequest, AgentWorkflowSubmissionRequest, WebhookSubscriptionRequest, EngineType, LanguageDetectionRequest, LessonRequest, QuizRequest, ResearchPackRequest,
    ResearchSearchRequest, SpeechRequest, SupportAnswerRequest, TranslationBatchRequest,
    TranslationDocumentRequest, TranslationRequest, WorkflowCreationRequest,
)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("aurora")

_ROOT = Path(__file__).resolve().parent
VERSION = "2.7.0"

# --------------------------------------------------------------------------- engines
# Preserve the legacy maps for callers/tests while sourcing all metadata and
# concurrency settings from one reusable engine registry.
REGISTRY = EngineRegistry().load()
ENGINE_SPECS: Dict[str, tuple] = {
    key: (definition.module, definition.class_name)
    for key, definition in REGISTRY.definitions.items()
}
ENGINES: Dict[str, Any] = REGISTRY.engines
UNAVAILABLE: Dict[str, str] = REGISTRY.unavailable
SLOTS: Dict[str, threading.BoundedSemaphore] = REGISTRY.slots
BUILD_SLOT = threading.BoundedSemaphore(max(1, env_int("AURORA_MAX_CONCURRENT_BUILDS", 4)))
MEDIA_VIDEO_SLOT = threading.BoundedSemaphore(1)

# --------------------------------------------------------------------------- storage
OUTPUT_DIR = resolve_output_dir(os.getenv("AURORA_OUTPUT_DIR", "generated"))
purge_stale(
    OUTPUT_DIR,
    max(
        env_int("AURORA_RETENTION_MINUTES", 60) * 60,
        env_int("AURORA_JOB_RETENTION_HOURS", 24) * 3600,
    ),
)
STATE_DIR = Path(os.getenv("AURORA_STATE_DIR", str(OUTPUT_DIR / ".state"))).expanduser()
JOB_BACKEND = os.getenv("AURORA_JOB_BACKEND", "sqlite").strip().lower()
if JOB_BACKEND not in {"sqlite", "postgres"}:
    raise RuntimeError("AURORA_JOB_BACKEND must be 'sqlite' or 'postgres'.")
WEBHOOK_ALLOWED_HOSTS = {host.strip().lower() for host in os.getenv("AURORA_WEBHOOK_ALLOWED_HOSTS", "").split(",") if host.strip()}
SQLITE_JOB_DB = STATE_DIR / "creation_jobs.sqlite3"
LEGACY_WEBHOOK_DB = STATE_DIR / "webhooks.sqlite3"
if JOB_BACKEND == "postgres":
    SHARED_DATABASE_URL = os.getenv("AURORA_SHARED_DATABASE_URL", "").strip()
    if not SHARED_DATABASE_URL:
        raise RuntimeError("AURORA_SHARED_DATABASE_URL is required when AURORA_JOB_BACKEND=postgres.")
    OBJECT_STORE = S3ArtifactStore.from_env()
    JOB_STORE = PostgresJobStore(
        SHARED_DATABASE_URL, OUTPUT_DIR,
        retention_hours=env_int("AURORA_JOB_RETENTION_HOURS", 24),
        artifact_store=OBJECT_STORE,
    )
    WEBHOOK_STORE = PostgresWebhookStore(SHARED_DATABASE_URL, allowed_hosts=WEBHOOK_ALLOWED_HOSTS)
    SQLITE_STATE_MIGRATION_KEY = "sqlite-state-to-postgres-v1"
    SQLITE_STATE_PRESENT = SQLITE_JOB_DB.exists() or LEGACY_WEBHOOK_DB.exists()
    if SQLITE_STATE_PRESENT and not JOB_STORE.migration_completed(SQLITE_STATE_MIGRATION_KEY):
        if os.getenv("AURORA_MIGRATE_SQLITE_STATE", "false").strip().lower() not in {"1", "true", "yes"}:
            raise RuntimeError("SQLite state exists. Set AURORA_MIGRATE_SQLITE_STATE=true for the one-time migration before enabling PostgreSQL.")
        migrated_jobs = JOB_STORE.migrate_from_sqlite(SQLITE_JOB_DB) if SQLITE_JOB_DB.exists() else {"jobs": 0, "completed": 0, "failed_running": 0}
        migrated_webhooks = WEBHOOK_STORE.migrate_from(SQLITE_JOB_DB) if SQLITE_JOB_DB.exists() else {"subscriptions": 0, "deliveries": 0}
        legacy_hooks = WEBHOOK_STORE.migrate_from(LEGACY_WEBHOOK_DB) if LEGACY_WEBHOOK_DB.exists() else {"subscriptions": 0, "deliveries": 0}
        JOB_STORE.mark_migration_completed(SQLITE_STATE_MIGRATION_KEY, {
            "jobs": migrated_jobs, "webhooks": migrated_webhooks, "legacy_webhooks": legacy_hooks,
        })
        log.info("Migrated SQLite state: jobs=%s webhooks=%s legacy_webhooks=%s",
                 migrated_jobs, migrated_webhooks, legacy_hooks)
else:
    JOB_STORE = JobStore(
        SQLITE_JOB_DB, OUTPUT_DIR,
        retention_hours=env_int("AURORA_JOB_RETENTION_HOURS", 24),
    )
    WEBHOOK_STORE = WebhookStore(SQLITE_JOB_DB, allowed_hosts=WEBHOOK_ALLOWED_HOSTS)
    if LEGACY_WEBHOOK_DB.exists():
        migrated_webhooks = WEBHOOK_STORE.migrate_from(LEGACY_WEBHOOK_DB)
        if any(migrated_webhooks.values()):
            log.info("Migrated legacy webhook state: %s", migrated_webhooks)
if JOB_BACKEND == "postgres":
    AGENT_APPROVALS = PostgresWorkflowAgentStore(
        SHARED_DATABASE_URL,
        retention_hours=env_int("AURORA_AGENT_APPROVAL_RETENTION_HOURS", 24),
    )
    AGENT_APPROVALS_MIGRATION_KEY = "sqlite-agent-approvals-to-postgres-v1"
    LEGACY_AGENT_APPROVAL_DB = STATE_DIR / "agent_approvals.sqlite3"
    if not JOB_STORE.migration_completed(AGENT_APPROVALS_MIGRATION_KEY):
        migrated_agents = AGENT_APPROVALS.migrate_from_sqlite(LEGACY_AGENT_APPROVAL_DB)
        JOB_STORE.mark_migration_completed(AGENT_APPROVALS_MIGRATION_KEY, migrated_agents)
        log.info("Migrated legacy agent approvals to PostgreSQL: %s", migrated_agents)
else:
    AGENT_APPROVALS = AgentApprovalStore(
        STATE_DIR / "agent_approvals.sqlite3",
        retention_hours=env_int("AURORA_AGENT_APPROVAL_RETENTION_HOURS", 24),
    )
WEBHOOK_STOP = threading.Event()
WEBHOOK_THREAD: threading.Thread | None = None
JOB_EXECUTOR = ThreadPoolExecutor(max_workers=max(1, min(8, env_int("AURORA_JOB_WORKERS", 2))))
JOB_DISPATCH_MODE = os.getenv("AURORA_JOB_DISPATCH_MODE", "inline").strip().lower()
if JOB_DISPATCH_MODE not in {"inline", "external"}:
    raise RuntimeError("AURORA_JOB_DISPATCH_MODE must be 'inline' or 'external'.")
JOB_LEASE_SECONDS = max(30, env_int("AURORA_JOB_WORKER_LEASE_SECONDS", 180))
log.info("Output dir: %s; job state dir: %s", OUTPUT_DIR, STATE_DIR)

MIME_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".mp4": "video/mp4",
    ".zip": "application/zip",
}

API_KEY = os.getenv("AURORA_API_KEY", "").strip()
LIMITER = RateLimiter(env_int("AURORA_RATE_LIMIT", 20), 60)
TENANT_LIMITER = RateLimiter(env_int("AURORA_TENANT_RATE_LIMIT", 120), 60)

def _load_tenant_key_hashes() -> dict[str, str]:
    """Load tenant_id -> SHA-256(API key) hashes; never retain bearer tokens."""
    raw = os.getenv("AURORA_TENANT_API_KEYS_JSON", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("must be a JSON object")
        values = {}
        if not parsed:
            raise ValueError("must contain at least one tenant key")
        for tenant_id, digest in parsed.items():
            key = str(tenant_id).strip()[:80]
            value = str(digest).strip().lower()
            if not key or len(value) != 64 or not all(ch in "0123456789abcdef" for ch in value):
                raise ValueError("every tenant must map to a 64-character SHA-256 hex digest")
            values[key] = value
        return values
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("AURORA_TENANT_API_KEYS_JSON must map tenant IDs to SHA-256 key hashes.") from exc

TENANT_KEY_HASHES = _load_tenant_key_hashes()
EXPOSED_HEADERS = [
    "Content-Disposition",
    "X-Aurora-Engine",
    "X-Aurora-Artifact-Count",
    "X-Aurora-Duration-Ms",
    "X-Aurora-File-Size-Bytes",
    "X-Aurora-Provider",
    "X-Aurora-Artifact-Status",
    "X-Request-ID",
    "X-Aurora-Research-Source-Count",
    "X-Aurora-Research-Providers",
]

# --------------------------------------------------------------------------- app
app = FastAPI(
    title="AURORA Creation Engine",
    description=(
        "Hybrid modular backend: independent specialist engines (spreadsheet, "
        "presentation, document, design, image, video, code) built on a shared core "
        "for math, rendering, validation, and multi-provider AI planning."
    ),
    version=VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("AURORA_CORS_ORIGINS", "*").split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=EXPOSED_HEADERS,
)


class SmartRequest(BaseModel):
    """Plain-English request that the AI planner turns into a blueprint."""

    engine_type: EngineType
    prompt: str = Field(min_length=1, max_length=2000)
    theme: Dict[str, Any] | None = None
    allow_paid_inference: bool = False
    require_ai_video: bool = False

    @model_validator(mode="after")
    def enforce_payload_limit(self):
        size = len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"))
        if size > 1_800_000:
            raise ValueError("Smart-create payload exceeds the 1.8 MB limit.")
        return self


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    content_length = request.headers.get("content-length")
    if request.method in {"POST", "PUT", "PATCH"} and content_length:
        try:
            if int(content_length) > 2_000_000:
                return JSONResponse(status_code=413, content={"detail": "Request body exceeds the 2 MB limit.", "request_id": request_id})
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header.", "request_id": request_id})
    started = RUNTIME_METRICS.begin()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        route = request.scope.get("route")
        route_path = getattr(route, "path", "unmatched")
        elapsed_ms = (time.perf_counter() - started) * 1000
        RUNTIME_METRICS.finish(route_path, status_code, started)
        log.info(
            "%s %s -> %s in %dms [%s]",
            request.method,
            route_path,
            status_code,
            elapsed_ms,
            request_id,
        )


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    """Last line of defence: always answer with JSON and log the traceback."""
    request_id = getattr(request.state, "request_id", "-")
    log.exception("Unhandled error on %s [%s]", request.url.path, request_id)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred.", "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


def _client_ip(request: Request) -> str:
    # Never trust a client-supplied X-Forwarded-For value here. If a deployment
    # needs proxy-aware limits, configure trusted proxy handling at its ingress.
    return request.client.host if request.client else "unknown"


def guard(request: Request) -> str:
    """Authenticate an API client and return its opaque tenant identity."""
    ip = _client_ip(request)
    supplied = request.headers.get("x-api-key", "")
    principal: str
    if TENANT_KEY_HASHES:
        supplied_hash = hashlib.sha256(supplied.encode("utf-8")).hexdigest()
        principal = ""
        for tenant_id, expected_hash in TENANT_KEY_HASHES.items():
            if hmac.compare_digest(supplied_hash, expected_hash):
                principal = "tenant:" + tenant_id
        if not principal and API_KEY and hmac.compare_digest(supplied.encode(), API_KEY.encode()):
            principal = "legacy"
        if not principal:
            raise HTTPException(status_code=401, detail="Missing or invalid X-API-Key header.")
    elif API_KEY:
        if not hmac.compare_digest(supplied.encode(), API_KEY.encode()):
            raise HTTPException(status_code=401, detail="Missing or invalid X-API-Key header.")
        principal = "legacy"
    else:
        # Open deployments still isolate job ownership per caller address.
        principal = "public:" + hashlib.sha256(ip.encode("utf-8")).hexdigest()[:24]

    if not LIMITER.allow(ip):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please wait a moment and try again.",
            headers={"Retry-After": str(LIMITER.retry_after(ip))},
        )
    if not TENANT_LIMITER.allow(principal):
        raise HTTPException(
            status_code=429,
            detail="Tenant rate limit exceeded. Please wait before submitting more work.",
            headers={"Retry-After": str(TENANT_LIMITER.retry_after(principal))},
        )
    return principal


def _render_artifact(
    engine_type: str, title: str, data: Dict[str, Any], theme: Dict[str, Any] | None,
    allow_paid_inference: bool = False,
) -> FileResponse:
    """Shared build path used by both /create and /smart-create."""
    data = {**data, "allow_paid_inference": bool(allow_paid_inference)}
    engine = ENGINES.get(engine_type)
    if engine is None:
        if engine_type in UNAVAILABLE:
            raise HTTPException(
                status_code=503,
                detail=f"Engine '{engine_type}' is unavailable on this server. Check server logs for details.",
            )
        raise HTTPException(status_code=400, detail=f"Unknown engine_type: {engine_type}")

    if not BUILD_SLOT.acquire(timeout=2):
        raise HTTPException(
            status_code=503,
            detail="AURORA is at its current build capacity. Try again shortly.",
            headers={"Retry-After": "10"},
        )

    slot = SLOTS[engine_type]
    if not slot.acquire(timeout=2):
        BUILD_SLOT.release()
        raise HTTPException(
            status_code=503,
            detail=f"The {engine_type} engine is busy. Try again in a few seconds.",
            headers={"Retry-After": "10"},
        )

    started = time.perf_counter()
    temp_path: Path | None = None
    final_path: Path | None = None
    try:
        temp_path = Path(engine.build(title, data, theme))
        # Validate at the orchestration boundary as a final defence for every engine.
        suffix = temp_path.suffix or engine.extension
        Validator.verify_file(str(temp_path), suffix, min_size_bytes=64 if suffix == ".zip" else 512)
        # Derive the suffix from the actual artifact, not engine.extension, so a
        # multi-format engine (e.g. DOCX/PDF) never races on shared state.
        suffix = temp_path.suffix or engine.extension
        final_path = OUTPUT_DIR / f"{make_slug(title)}_{uuid.uuid4().hex[:8]}{suffix}"
        # shutil.move (unlike os.replace) also works across filesystems, e.g. /tmp -> /app.
        shutil.move(str(temp_path), str(final_path))
        size = final_path.stat().st_size
        provider = getattr(engine, "last_provider", None)
    except ValidationError as exc:
        safe_unlink(temp_path)
        safe_unlink(final_path)
        raise HTTPException(status_code=422, detail=f"Validation failed: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        log.exception("Engine '%s' failed", engine_type)
        safe_unlink(temp_path)
        safe_unlink(final_path)
        raise HTTPException(status_code=500, detail="The selected engine could not complete this request.") from exc
    finally:
        slot.release()
        BUILD_SLOT.release()

    headers = {
        "X-Aurora-Engine": engine_type,
        "X-Aurora-Duration-Ms": str(int((time.perf_counter() - started) * 1000)),
        "X-Aurora-File-Size-Bytes": str(size),
    }
    if provider:
        headers["X-Aurora-Provider"] = provider
    if engine_type == "video" and provider == "huggingface-zerogpu-ltx-2.3":
        headers["X-Aurora-Artifact-Status"] = "ai-generated"
    elif engine_type == "video" and provider == "local-slideshow":
        headers["X-Aurora-Artifact-Status"] = "local-fallback"
    else:
        headers["X-Aurora-Artifact-Status"] = "placeholder" if engine_type == "image" and provider == "local-fallback" else "generated"

    return FileResponse(
        path=final_path,
        media_type=MIME_TYPES.get(suffix, "application/octet-stream"),
        filename=final_path.name,
        headers=headers,
        # Files are one-shot downloads, so remove them once they've been sent.
        background=BackgroundTask(safe_unlink, final_path),
    )


# --------------------------------------------------------------------------- routes
@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    html_file = _ROOT / "index.html"
    if html_file.exists():
        return HTMLResponse(html_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>AURORA Creation Engine</h1><p>Visit <a href='/docs'>/docs</a></p>")


@app.get("/api/v1/capabilities")
def capabilities(_: str = Depends(guard)) -> dict:
    """List all platform capability families with honest live status."""
    return capability_snapshot(
        set(ENGINES),
        research_configured=bool(configured_research_providers()),
        translation_configured=bool(configured_translation_providers()),
    )


@app.get("/api/v1/platform/readiness")
def platform_readiness_report(_: str = Depends(guard)) -> dict:
    """Report proven platform capabilities and explicit deployment blockers."""
    snapshot = capability_snapshot(
        set(ENGINES),
        research_configured=bool(configured_research_providers()),
        translation_configured=bool(configured_translation_providers()),
    )
    return platform_readiness(
        JOB_DISPATCH_MODE, JOB_STORE.queue_snapshot(),
        int(snapshot.get("capability_count", 0)), evaluation_available=True,
    )


@app.post("/api/v1/evaluations/run")
async def run_platform_evaluations(request: Request, _: str = Depends(guard)) -> JSONResponse:
    """Run bounded offline acceptance checks without invoking paid providers."""
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Expected a JSON object.") from exc
    if not isinstance(payload, dict) or set(payload) - {"checks"}:
        raise HTTPException(status_code=422, detail="Only the optional checks array is accepted.")
    checks = payload.get("checks")
    if checks is not None and (
        not isinstance(checks, list) or not checks or len(checks) > 10
        or any(not isinstance(item, str) or len(item) > 80 for item in checks)
    ):
        raise HTTPException(status_code=422, detail="checks must contain 1-10 registered check names.")
    try:
        result = run_evaluations(checks)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return JSONResponse(status_code=200 if result["status"] == "passed" else 503, content=result)


@app.get("/api/v1/engines")
def engine_catalogue(_: str = Depends(guard)) -> dict:
    """Expose the seven specialist artifact engines and their live load state."""
    snapshot = REGISTRY.snapshot()
    for engine_id, details in snapshot.items():
        details["status"] = "available" if engine_id in ENGINES else "unavailable"
    return {"service": "AURORA Creation Engine", "engines": snapshot}


@app.get("/api/v1/providers")
def providers(_: str = Depends(guard)) -> dict:
    """Return configured provider names and engine coverage without exposing secrets."""
    return provider_snapshot()


@app.get("/.well-known/mcp.json")
def mcp_manifest() -> dict:
    """Public discovery metadata; actual tool calls still require API authentication."""
    return {
        "name": "AURORA Creation Engine",
        "version": VERSION,
        "transport": "streamable-http-jsonrpc",
        "endpoint": "/mcp",
        "protocol_versions": ["2025-03-26", "2024-11-05"],
        "authentication": "X-API-Key when configured",
    }


@app.post("/mcp")
async def mcp_endpoint(request: Request, _: str = Depends(guard)):
    """Stateless MCP-compatible JSON-RPC endpoint for bounded AURORA tools."""
    try:
        message = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON.") from exc
    snapshot = capability_snapshot(
        set(ENGINES),
        research_configured=bool(configured_research_providers()),
        translation_configured=bool(configured_translation_providers()),
    )
    response = handle_mcp_message(message, capabilities=snapshot)
    if response is None:
        return Response(status_code=202)
    return JSONResponse(content=response)


@app.post("/api/v1/research/search")
def research_search_endpoint(payload: ResearchSearchRequest, _: str = Depends(guard)) -> dict:
    """Search configured providers and return their source records with provenance."""
    try:
        return research_search(payload.query, payload.max_results)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ResearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ResearchProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/v1/research/pack")
def research_pack(payload: ResearchPackRequest, owner: str = Depends(guard)) -> FileResponse:
    """Turn provider-sourced research into a document, presentation and workbook ZIP."""
    try:
        result = research_search(payload.query, payload.max_results)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ResearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ResearchProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    sources = result.get("sources") or []
    if not sources:
        raise HTTPException(status_code=404, detail="Configured search providers returned no usable sources.")

    providers = ", ".join(result.get("providers_succeeded") or [])
    source_paragraphs = []
    for index, source in enumerate(sources, start=1):
        source_paragraphs.append(
            f"{index}. {source.get('title') or 'Untitled source'}\n"
            f"URL: {source.get('url') or 'Not supplied'}\n"
            f"Published metadata: {source.get('published_at') or 'Not supplied'}\n"
            f"Providers: {', '.join(source.get('providers') or [])}\n"
            f"Provider snippet: {source.get('snippet') or 'No snippet supplied.'}"
        )

    document_task = {
        "engine_type": "document",
        "title": f"Research Brief - {payload.query[:120]}",
        "data": {
            "format": payload.document_format,
            "subtitle": "Source-discovery report - original sources require independent review",
            "sections": [
                {
                    "heading": "Research scope and limitations",
                    "paragraphs": [
                        f"Research query: {result['query']}",
                        f"Generated at: {result['generated_at']}",
                        f"Search providers that returned successfully: {providers}",
                        f"Usable source records: {len(sources)}",
                        "This pack organises provider-supplied search results. It does not independently verify the truth, completeness, date or licensing of any source. Review original pages before relying on claims."
                    ],
                    "bullets": [
                        "Provider snippets may be incomplete or outdated",
                        "Search ranking is not a measure of factual reliability",
                        "Publication metadata is shown only when supplied by the provider"
                    ]
                },
                {
                    "heading": "Source records",
                    "paragraphs": source_paragraphs,
                    "bullets": ["Open the original URL and evaluate the source before citing or reusing it."]
                }
            ]
        }
    }
    tasks = [document_task]

    if payload.include_presentation:
        slides = [{
            "title": "Research brief",
            "bullets": [
                f"Query: {result['query']}",
                f"{len(sources)} usable source records returned",
                f"Providers succeeded: {providers}",
                "Search snippets are leads for review, not verified conclusions."
            ],
            "notes": "Generated by AURORA Research + Presentation engines. Verify all sources independently."
        }]
        for group_index in range(0, len(sources), 3):
            group = sources[group_index:group_index + 3]
            bullets = [
                f"{source_index}. {source.get('title') or 'Untitled source'} — "
                f"{(source.get('snippet') or 'No snippet supplied.')[:220]}"
                for source_index, source in enumerate(group, start=group_index + 1)
            ]
            notes = "\n".join(
                f"{source.get('title') or 'Untitled'}: {source.get('url') or 'URL unavailable'} "
                f"[providers: {', '.join(source.get('providers') or [])}]"
                for source in group
            )
            slides.append({
                "title": f"Source findings {group_index + 1}-{group_index + len(group)}",
                "bullets": bullets,
                "notes": notes
            })
        slides.append({
            "title": "Verification checklist",
            "bullets": [
                "Open the original source pages",
                "Check publication dates and primary evidence",
                "Compare important claims across independent sources",
                "Confirm rights and licensing before reuse"
            ]
        })
        tasks.append({
            "engine_type": "presentation",
            "title": f"Research Presentation - {payload.query[:100]}",
            "data": {"subtitle": f"{len(sources)} provider-supplied source records", "transition": "fade", "slides": slides}
        })

    if payload.include_spreadsheet:
        rows = [
            {"category": str(source.get("title") or f"Source {index}")[:180], "value": index}
            for index, source in enumerate(sources, start=1)
        ]
        source_notes = "Source URLs (open and verify; rank is retrieval order, not a quality score): " + " | ".join(
            f"{index}. {source.get('url') or 'URL unavailable'}"
            for index, source in enumerate(sources, start=1)
        )
        tasks.append({
            "engine_type": "spreadsheet",
            "title": f"Research Sources - {payload.query[:100]}",
            "data": {
                "rows": rows,
                "category_key": "category",
                "value_key": "value",
                "formulas": {"Source count": str(len(sources))},
                "notes": source_notes[:800]
            }
        })

    workflow = WorkflowCreationRequest(
        title=f"AURORA Research Pack - {payload.query[:120]}",
        tasks=tasks
    )
    response = workflow_create(workflow, owner)
    response.headers["X-Aurora-Research-Source-Count"] = str(len(sources))
    response.headers["X-Aurora-Research-Providers"] = ",".join(result.get("providers_succeeded") or [])
    return response


@app.post("/api/v1/math/summarize")
def math_summarize(payload: MathSummaryRequest, _: str = Depends(guard)) -> dict:
    """Return deterministic descriptive statistics for a bounded numeric series."""
    try:
        return summarize_values(payload.values)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/math/evaluate")
def math_evaluate(payload: MathFormulaRequest, _: str = Depends(guard)) -> dict:
    """Safely evaluate a numeric arithmetic expression without executing code."""
    try:
        return {"expression": payload.expression, "value": evaluate_expression(payload.expression)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/translate/detect")
def translate_detect(payload: LanguageDetectionRequest, _: str = Depends(guard)) -> dict:
    """Identify the likely language of supplied text using local detection."""
    try:
        return detect_language(payload.text, prefer_provider=True)
    except TranslationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/v1/translate/languages")
def translate_languages(_: str = Depends(guard)) -> dict:
    """Return the union of language catalogues from configured translation providers."""
    try:
        return translation_languages()
    except TranslationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TranslationProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/v1/translate")
def translate(payload: TranslationRequest, _: str = Depends(guard)) -> dict:
    """Translate text with auto-detection and configured-provider fallback."""
    try:
        return translate_text(payload.text, payload.target_language, payload.source_language)
    except TranslationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TranslationProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/translate/document")
def translate_document(payload: TranslationDocumentRequest, _: str = Depends(guard)) -> FileResponse:
    """Translate text and render the result as a DOCX or PDF artifact."""
    try:
        translated = translate_text(payload.text, payload.target_language, payload.source_language)
    except TranslationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TranslationProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sections = [{
        "heading": "Translated text",
        "paragraphs": [translated["translated_text"]],
    }]
    if payload.include_original:
        sections.insert(0, {"heading": "Original text", "paragraphs": [payload.text]})
    return _render_artifact(
        "document",
        payload.title,
        {
            "format": payload.document_format,
            "subtitle": f"Translated {translated['source_language']} to {translated['target_language']} using {translated['provider']}",
            "sections": sections,
        },
        None,
        allow_paid_inference=False,
    )


@app.post("/api/v1/translate/file")
def translate_file(
    file: UploadFile = File(...),
    target_language: str = Form(...),
    source_language: str = Form("auto"),
    output_format: str = Form("docx"),
    include_original: bool = Form(False),
    _: str = Depends(guard),
) -> FileResponse:
    """Translate selectable text from TXT, DOCX or PDF and create a translated DOCX/PDF."""
    if output_format not in {"docx", "pdf"}:
        raise HTTPException(status_code=422, detail="output_format must be docx or pdf.")
    try:
        raw = file.file.read(8 * 1024 * 1024 + 1)
        original = extract_document_text(file.filename or "", raw)
        translated = translate_text(original, target_language, source_language)
    except TranslationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TranslationProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    title = Path(file.filename or "translated-document").stem[:140] or "Translated document"
    sections = [{"heading": "Translated text", "paragraphs": [translated["translated_text"]]}]
    if include_original:
        sections.insert(0, {"heading": "Original text", "paragraphs": [original]})
    blueprint = {
        "format": output_format,
        "subtitle": "Translated document; source language " + translated["source_language"] + "; target language " + translated["target_language"] + "; provider " + translated["provider"],
        "sections": sections,
    }
    return _render_artifact("document", title, blueprint, None, allow_paid_inference=False)

@app.post("/api/v1/translate/batch")
def translate_many(payload: TranslationBatchRequest, _: str = Depends(guard)) -> dict:
    """Translate up to 50 text segments while preserving their order."""
    try:
        return translate_batch(payload.texts, payload.target_language, payload.source_language)
    except TranslationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TranslationProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/audio/speech")
def audio_speech(payload: SpeechRequest, _: str = Depends(guard)) -> FileResponse:
    """Create a standalone MP3 speech file using the speech provider."""
    try:
        path = synthesize_speech(payload.text, payload.voice, payload.rate)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Speech synthesis is temporarily unavailable.") from exc
    return FileResponse(
        path, media_type="audio/mpeg", filename=f"{make_slug(payload.text[:48]) or 'aurora-speech'}.mp3",
        background=BackgroundTask(safe_unlink, path),
        headers={"X-Aurora-Engine": "audio", "X-Aurora-Provider": "edge-tts"},
    )


@app.post("/api/v1/audio/transcribe")
def audio_transcribe(
    media_ref: str = Form(...),
    allow_paid_inference: bool = Form(False),
    _: str = Depends(guard),
) -> dict:
    """Transcribe a previously uploaded audio reference with explicit hosted-inference approval."""
    if not allow_paid_inference or os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"}:
        raise HTTPException(status_code=403, detail="Audio transcription requires explicit request and server approval.")
    try:
        result = inspect_media(media_ref, allow_paid_inference=True)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result.get("kind") != "audio":
        raise HTTPException(status_code=422, detail="The supplied media reference is not an audio file.")
    if not result.get("transcript"):
        raise HTTPException(status_code=503, detail="The configured speech recognition provider did not return a transcript.")
    return {"media_ref": media_ref, "transcript": result["transcript"], "analysis_level": result.get("analysis_level"), "provider": "huggingface-asr"}


@app.post("/api/v1/education/lesson")
def education_lesson(payload: LessonRequest, _: str = Depends(guard)) -> dict:
    """Build a structured lesson scaffold from a topic and optional supplied source."""
    try:
        return build_lesson(payload.topic, payload.level, payload.objectives, payload.source_material)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/education/quiz")
def education_quiz(payload: QuizRequest, _: str = Depends(guard)) -> dict:
    """Create source-grounded practice prompts without fabricating a factual answer key."""
    try:
        return build_quiz(payload.topic, payload.source_material, payload.question_count)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/support/answer")
def support_answer(payload: SupportAnswerRequest, _: str = Depends(guard)) -> dict:
    """Retrieve relevant passages from a caller-supplied support knowledge base."""
    try:
        return answer_from_knowledge(payload.question, payload.knowledge, payload.max_sources)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/business/metrics")
def business_metrics(payload: BusinessMetricsRequest, _: str = Depends(guard)) -> dict:
    """Calculate KPI changes from caller-supplied business figures only."""
    try:
        return analyze_metrics(payload.metrics)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/agents/plan")
def agents_plan(payload: AgentPlanRequest, _: str = Depends(guard)) -> dict:
    """Create a bounded internal task plan; does not execute external side effects."""
    try:
        return plan_agent_task(payload.goal, payload.actions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/agents/plan-workflow")
def agents_plan_workflow(payload: AgentWorkflowPlanRequest, _: str = Depends(guard)) -> dict:
    """Turn a natural-language goal into a validated proposal; never submits or executes it."""
    try:
        return plan_workflow(payload.goal, payload.context)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/agents/plan-workflow")
def plan_agent_workflow(payload: AgentWorkflowPlanRequest, _: str = Depends(guard)) -> dict:
    """Convert a goal into a validated local workflow proposal; never submits or executes it."""
    try:
        return plan_workflow(payload.goal, payload.context)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/agents/workflows", status_code=202)
def submit_agent_workflow(payload: AgentWorkflowSubmissionRequest, owner: str = Depends(guard)) -> dict:
    """Create a durable multi-step proposal; no step runs before explicit approval."""
    if JOB_BACKEND != "postgres" or not hasattr(AGENT_APPROVALS, "create_workflow"):
        raise HTTPException(status_code=503, detail="Multi-step agent workflows require the configured PostgreSQL shared runtime.")
    if JOB_DISPATCH_MODE != "external":
        raise HTTPException(status_code=503, detail="Multi-step agent workflows require the separate worker in external dispatch mode.")
    steps = [step.model_dump(mode="json") for step in payload.steps]
    try:
        approval = AGENT_APPROVALS.create_workflow(owner, payload.goal, steps)
    except OverflowError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": "30"}) from exc
    approval["approval_url"] = f"/api/v1/agents/tasks/{approval['approval_id']}"
    approval["approve_url"] = f"/api/v1/agents/tasks/{approval['approval_id']}/approve"
    approval["notice"] = "This workflow is paused. Review every step and explicitly approve it before execution."
    return approval


@app.post("/api/v1/agents/tasks", status_code=202)
def submit_agent_task(payload: AgentTaskSubmissionRequest, owner: str = Depends(guard)) -> dict:
    """Create a tenant-owned proposal; no worker starts before explicit approval."""
    request_data = payload.request.model_dump(mode="json")
    try:
        approval = AGENT_APPROVALS.create(owner, payload.goal, request_data)
    except OverflowError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": "30"}) from exc
    approval["approval_url"] = f"/api/v1/agents/tasks/{approval['approval_id']}"
    approval["approve_url"] = f"/api/v1/agents/tasks/{approval['approval_id']}/approve"
    approval["reject_url"] = f"/api/v1/agents/tasks/{approval['approval_id']}/reject"
    approval["notice"] = "This task is not running. Review the goal and payload, then explicitly approve it."
    return approval


@app.get("/api/v1/agents/tasks/{approval_id}")
def get_agent_task(approval_id: str, owner: str = Depends(guard)) -> dict:
    record = AGENT_APPROVALS.get(owner, approval_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Agent approval not found.")
    if record.get("job_id"):
        record["job_status_url"] = f"/api/v1/jobs/{record['job_id']}"
        record["job_download_url"] = f"/api/v1/jobs/{record['job_id']}/download"
        if JOB_BACKEND == "postgres" and hasattr(AGENT_APPROVALS, "sync_job_status"):
            AGENT_APPROVALS.sync_job_status(approval_id, JOB_STORE.get(owner, record["job_id"]))
            record = AGENT_APPROVALS.get(owner, approval_id) or record
            record["job_status_url"] = f"/api/v1/jobs/{record['job_id']}"
            record["job_download_url"] = f"/api/v1/jobs/{record['job_id']}/download"
    return record


@app.post("/api/v1/agents/tasks/{approval_id}/approve", status_code=202)
def approve_agent_task(approval_id: str, owner: str = Depends(guard)) -> dict:
    """Approve once, then submit the already validated bounded job to the existing queue."""
    record = AGENT_APPROVALS.approve(owner, approval_id)
    if record is None:
        existing = AGENT_APPROVALS.get(owner, approval_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Agent approval not found.")
        raise HTTPException(status_code=409, detail=f"Approval is already {existing['state']} or no longer pending.")
    request_data = record["request"]
    if isinstance(request_data, dict) and "agent_workflow" in request_data:
        result = AGENT_APPROVALS.start_workflow(approval_id, request_data["agent_workflow"])
        if result is None:
            raise HTTPException(status_code=409, detail="The approved workflow could not be started.")
        return {"approval_id": approval_id, "state": result["state"],
                "steps": result.get("steps", []),
                "notice": "Workflow approved. Each step runs through the bounded internal tool registry; approval checkpoints pause execution."}
    job_id = None
    try:
        engine_label = "workflow" if request_data.get("job_type") == "workflow" else str(request_data.get("engine_type"))
        job_id = JOB_STORE.create(owner, request_data, str(request_data.get("title") or record["goal"]), engine_label)
        AGENT_APPROVALS.mark_submitted(approval_id, job_id)
        if JOB_DISPATCH_MODE == "inline":
            JOB_EXECUTOR.submit(_execute_async_job, job_id)
    except Exception as exc:
        if job_id:
            JOB_STORE.fail_queued(job_id, "The approved task could not be handed to a worker.")
        AGENT_APPROVALS.mark_failed(approval_id)
        if isinstance(exc, OverflowError):
            raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": "30"}) from exc
        if isinstance(exc, RuntimeError):
            raise HTTPException(status_code=503, detail="The creation worker pool is unavailable.") from exc
        log.exception("Could not submit approved agent task [%s]", approval_id)
        raise HTTPException(status_code=503, detail="The approved task could not be submitted.") from exc
    return {"approval_id": approval_id, "state": "submitted", "job_id": job_id,
            "status_url": f"/api/v1/jobs/{job_id}", "download_url": f"/api/v1/jobs/{job_id}/download",
            "notice": "Approval accepted. Paid inference remains disabled for this agent workflow."}


@app.post("/api/v1/agents/tasks/{approval_id}/steps/{ordinal}/approve")
def approve_agent_step(approval_id: str, ordinal: int, owner: str = Depends(guard)) -> dict:
    if JOB_BACKEND != "postgres" or not hasattr(AGENT_APPROVALS, "approve_workflow_step"):
        raise HTTPException(status_code=503, detail="Step checkpoints require the PostgreSQL shared runtime.")
    if ordinal < 1 or ordinal > 12:
        raise HTTPException(status_code=422, detail="Step ordinal must be between 1 and 12.")
    if not AGENT_APPROVALS.approve_workflow_step(owner, approval_id, ordinal):
        raise HTTPException(status_code=409, detail="This step is not waiting for your approval.")
    return {"approval_id": approval_id, "step": ordinal, "state": "queued"}


@app.post("/api/v1/agents/tasks/{approval_id}/steps/{ordinal}/reject")
def reject_agent_step(approval_id: str, ordinal: int, owner: str = Depends(guard)) -> dict:
    if JOB_BACKEND != "postgres" or not hasattr(AGENT_APPROVALS, "reject_workflow_step"):
        raise HTTPException(status_code=503, detail="Step checkpoints require the PostgreSQL shared runtime.")
    if ordinal < 1 or ordinal > 12:
        raise HTTPException(status_code=422, detail="Step ordinal must be between 1 and 12.")
    if not AGENT_APPROVALS.reject_workflow_step(owner, approval_id, ordinal):
        raise HTTPException(status_code=409, detail="This workflow is not waiting for step approval.")
    return {"approval_id": approval_id, "step": ordinal, "state": "rejected"}


@app.post("/api/v1/agents/tasks/{approval_id}/cancel")
def cancel_agent_task(approval_id: str, owner: str = Depends(guard)) -> dict:
    """Cancel a queued PostgreSQL-backed agent task before its worker claims it."""
    if not hasattr(AGENT_APPROVALS, "cancel"):
        raise HTTPException(status_code=503, detail="Durable agent cancellation requires the PostgreSQL shared runtime.")
    record = AGENT_APPROVALS.get(owner, approval_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Agent task not found.")
    if isinstance(record.get("request"), dict) and "agent_workflow" in record["request"]:
        if not AGENT_APPROVALS.cancel_workflow(owner, approval_id):
            raise HTTPException(status_code=409, detail="The workflow is running or has reached a terminal state.")
        return {"approval_id": approval_id, "state": "cancelled"}
    if record.get("job_id"):
        if not JOB_STORE.cancel(owner, record["job_id"]):
            raise HTTPException(status_code=409, detail="The task is already running or has reached a terminal state.")
        # PostgreSQL queue cancellation updates the agent task and step in the same transaction.
        return {"approval_id": approval_id, "state": "cancelled"}
    if not AGENT_APPROVALS.cancel(owner, approval_id):
        raise HTTPException(status_code=409, detail="The task can no longer be cancelled.")
    return {"approval_id": approval_id, "state": "cancelled"}


@app.post("/api/v1/agents/tasks/{approval_id}/reject")
def reject_agent_task(approval_id: str, owner: str = Depends(guard)) -> dict:
    if not AGENT_APPROVALS.reject(owner, approval_id):
        existing = AGENT_APPROVALS.get(owner, approval_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Agent approval not found.")
        raise HTTPException(status_code=409, detail=f"Approval is already {existing['state']} or no longer pending.")
    return {"approval_id": approval_id, "state": "rejected"}


@app.post("/api/v1/webhooks", status_code=201)
def create_webhook_subscription(payload: WebhookSubscriptionRequest, owner: str = Depends(guard)) -> dict:
    """Register a signed HTTPS callback on an operator-allowlisted hostname."""
    if not WEBHOOK_ALLOWED_HOSTS:
        raise HTTPException(status_code=503, detail="Webhook delivery is disabled; the operator has not configured AURORA_WEBHOOK_ALLOWED_HOSTS.")
    try:
        return WEBHOOK_STORE.create_subscription(owner, payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OverflowError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@app.get("/api/v1/webhooks")
def list_webhook_subscriptions(owner: str = Depends(guard)) -> dict:
    return {"subscriptions": WEBHOOK_STORE.list_subscriptions(owner)}


@app.delete("/api/v1/webhooks/{subscription_id}", status_code=200)
def delete_webhook_subscription(subscription_id: str, owner: str = Depends(guard)) -> dict:
    if not WEBHOOK_STORE.delete_subscription(owner, subscription_id):
        raise HTTPException(status_code=404, detail="Webhook subscription not found.")
    return {"subscription_id": subscription_id, "state": "disabled"}


@app.get("/api/v1/webhooks/deliveries")
def list_webhook_deliveries(owner: str = Depends(guard)) -> dict:
    """List recent delivery attempts for the authenticated tenant only."""
    return {"deliveries": WEBHOOK_STORE.list_deliveries(owner)}


@app.post("/api/v1/webhooks/deliveries/{delivery_id}/retry", status_code=202)
def retry_webhook_delivery(delivery_id: str, owner: str = Depends(guard)) -> dict:
    """Requeue a dead delivery owned by this tenant."""
    if not WEBHOOK_STORE.retry_dead(owner, delivery_id):
        raise HTTPException(status_code=404, detail="Retryable webhook delivery not found.")
    return {"delivery_id": delivery_id, "state": "queued"}


@app.get("/ops/metrics")
def runtime_metrics() -> dict:
    """Aggregate, privacy-preserving process telemetry for production monitoring."""
    return RUNTIME_METRICS.snapshot()


@app.get("/readyz")
def readiness() -> JSONResponse:
    """Deployment readiness gate for all required creation engines.

    Liveness remains available through /health even when an optional engine is
    missing; /readyz is strict so deploy checks can distinguish a running
    process from a fully loaded creation service.
    """
    required = set(ENGINE_SPECS)
    available = sorted(required.intersection(ENGINES))
    missing = sorted(required.difference(ENGINES))
    ready = not missing
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "degraded",
            "service": "AURORA Creation Engine",
            "version": VERSION,
            "required_engines": sorted(required),
            "available_engines": available,
            "missing_engines": missing,
            "workflow_create": ready,
            "paid_inference_default": False,
            "job_dispatch_mode": JOB_DISPATCH_MODE,
            "job_queue": JOB_STORE.queue_snapshot(),
        },
    )


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok" if all(name in ENGINES for name in ("spreadsheet", "presentation", "document", "design", "image", "video", "code")) else "degraded",
        "service": "AURORA Creation Engine",
        "workflow_create": all(name in ENGINES for name in ENGINE_SPECS),
        "missing_engines": sorted(set(ENGINE_SPECS).difference(ENGINES)),
        "version": VERSION,
        "job_dispatch_mode": JOB_DISPATCH_MODE,
        "job_queue": JOB_STORE.queue_snapshot(),
        "engines": sorted(ENGINES.keys()),
        "engine_registry": REGISTRY.snapshot(),
        "unavailable": {name: "Engine failed to load; check server logs." for name in UNAVAILABLE},
        "auth_required": bool(API_KEY or TENANT_KEY_HASHES),
        "image_provider_hf": bool(os.getenv("HF_TOKEN2") or os.getenv("HF_TOKEN")),
        "image_provider_fal": bool((os.getenv("FAL_API_KEY") or os.getenv("FAL_KEY")) and os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() in {"1", "true", "yes"}),
        "image_provider_pollinations": bool(os.getenv("POLLINATIONS_API_KEY")),
        "image_provider_local": bool(os.getenv("AURORA_LOCAL_IMAGE_MODEL")),
        "video_provider": os.getenv("AURORA_VIDEO_PROVIDER", "local"),
        "video_provider_fal_configured": bool((os.getenv("FAL_API_KEY") or os.getenv("FAL_KEY")) and os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() in {"1", "true", "yes"} and os.getenv("AURORA_VIDEO_PROVIDER", "local").lower() == "fal"),
        "paid_inference_requires_request_approval": True,
        "planner_groq": bool(os.getenv("GROQ_API_KEY")),
        "planner_gemini": bool(os.getenv("GEMINI_API_KEY")),
        "translation_providers": configured_translation_providers(),
        "translation_auto_detection": True,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }



@app.post("/api/v1/media/upload")
async def media_upload(file: UploadFile = File(...), _: None = Depends(guard)) -> dict:
    """Store a bounded media upload and return an opaque reusable reference."""
    from core.media_intelligence import MAX_UPLOAD_BYTES
    try:
        raw = await file.read(MAX_UPLOAD_BYTES + 1)
        record = store_media(raw, file.filename or "upload", file.content_type)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()
    return {key: value for key, value in record.items() if key != "path"}


@app.post("/api/v1/media/inspect")
def media_inspect(
    media_ref: str = Form(...),
    allow_paid_inference: bool = Form(False),
    _: None = Depends(guard),
) -> dict:
    """Return technical metadata and, only with explicit approval, optional image captioning."""
    try:
        return inspect_media(media_ref, allow_paid_inference=allow_paid_inference)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/v1/media/image-to-image")
def media_image_to_image(
    media_ref: str = Form(...),
    prompt: str = Form(..., min_length=1, max_length=1000),
    allow_paid_inference: bool = Form(False),
    _: None = Depends(guard),
) -> FileResponse:
    """Transform a referenced image with an explicitly approved hosted image-to-image model."""
    if not allow_paid_inference or os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"}:
        raise HTTPException(status_code=403, detail="Image-to-image inference requires explicit request and server approval.")
    token = os.getenv("HF_TOKEN2") or os.getenv("HF_TOKEN")
    if not token:
        raise HTTPException(status_code=503, detail="No approved image-to-image inference provider is configured.")
    try:
        _, source = resolve_media_ref(media_ref, expected_kind="image")
        from huggingface_hub import InferenceClient
        with __import__("PIL.Image", fromlist=["Image"]).open(source) as image:
            result = InferenceClient(
                provider=os.getenv("AURORA_HF_IMAGE_PROVIDER", "auto"),
                api_key=token,
                timeout=int(os.getenv("AURORA_HF_IMAGE_TIMEOUT", "180")),
            ).image_to_image(
                image,
                prompt,
                model=os.getenv("AURORA_HF_IMAGE_TO_IMAGE_MODEL", "timbrooks/instruct-pix2pix"),
            )
        output = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
        output_path = Path(output.name)
        output.close()
        result.convert("RGB").save(output_path, format="PNG", optimize=True)
        Validator.verify_file(str(output_path), ".png", min_size_bytes=512)
        generated_ref = store_media(output_path.read_bytes(), "aurora-transform.png", "image/png")["media_ref"]
        return FileResponse(
            output_path, media_type="image/png", filename="aurora-image-transform.png",
            background=BackgroundTask(safe_unlink, output_path),
            headers={"X-Aurora-Engine": "image-to-image", "X-Aurora-Provider": "huggingface-inference-providers"},
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("Image-to-image transformation failed")
        raise HTTPException(status_code=502, detail=f"Image transformation unavailable ({type(exc).__name__}).") from exc


@app.post("/api/v1/media/image-to-video")
def media_image_to_video(
    media_ref: str = Form(...),
    prompt: str = Form(..., min_length=1, max_length=1000),
    duration: int = Form(5, ge=2, le=12),
    _: None = Depends(guard),
) -> FileResponse:
    """Create a lightweight local motion clip from a reference image (no hosted inference)."""
    if not MEDIA_VIDEO_SLOT.acquire(timeout=2):
        raise HTTPException(
            status_code=503,
            detail="The local video renderer is busy. Please retry shortly.",
            headers={"Retry-After": "10"},
        )

    base = None
    video = None
    still_path: Path | None = None
    output_path: Path | None = None
    response_owns_output = False
    try:
        _, source = resolve_media_ref(media_ref, expected_kind="image")
        from PIL import Image
        # MoviePy 1.0.3 still references PIL.Image.ANTIALIAS, removed in Pillow 10.
        # Keep the pinned MoviePy renderer compatible with the current Pillow release.
        if not hasattr(Image, "ANTIALIAS") and hasattr(Image, "Resampling"):
            Image.ANTIALIAS = Image.Resampling.LANCZOS
        from moviepy.editor import ImageClip, CompositeVideoClip
        with Image.open(source) as original:
            image = original.convert("RGB")
            image.thumbnail((1280, 720))
            canvas = Image.new("RGB", (1280, 720), (8, 12, 22))
            canvas.paste(image, ((1280 - image.width) // 2, (720 - image.height) // 2))
            from PIL import ImageDraw
            draw = ImageDraw.Draw(canvas)
            draw.rectangle((0, 650, 1280, 720), fill=(8, 12, 22))
            draw.text((36, 675), prompt[:150], fill=(255, 255, 255))
            still = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
            still_path = Path(still.name)
            still.close()
            canvas.save(still_path, format="JPEG", quality=92)

        base = ImageClip(str(still_path)).set_duration(duration)
        moving = base.resize(lambda t: 1.0 + 0.07 * (t / max(duration, 1))).set_position("center")
        video = CompositeVideoClip([moving], size=(1280, 720)).set_duration(duration)
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4")
        output_path = Path(handle.name)
        handle.close()
        video.write_videofile(str(output_path), fps=24, codec="libx264", audio=False, logger=None)
        Validator.verify_file(str(output_path), ".mp4", min_size_bytes=5000)
        with output_path.open("rb") as stream:
            stream.seek(4)
            if stream.read(4) != b"ftyp":
                raise ValidationError("The generated video is not a valid MP4.")

        response = FileResponse(
            output_path, media_type="video/mp4", filename="aurora-image-motion.mp4",
            background=BackgroundTask(safe_unlink, output_path),
            headers={"X-Aurora-Engine": "image-to-video", "X-Aurora-Provider": "local-motion"},
        )
        response_owns_output = True
        return response
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("Image-to-video rendering failed")
        raise HTTPException(status_code=502, detail=f"Image-to-video rendering unavailable ({type(exc).__name__}).") from exc
    finally:
        # Always release MoviePy readers and temporary stills, including failed renders.
        for clip in (video, base):
            if clip is not None:
                try:
                    clip.close()
                except Exception:
                    log.warning("Could not close a MoviePy clip cleanly", exc_info=True)
        safe_unlink(still_path)
        if output_path is not None and not response_owns_output:
            safe_unlink(output_path)
        MEDIA_VIDEO_SLOT.release()


def _webhook_dispatch_loop() -> None:
    """Deliver due outbox records; durable state and leases make restarts safe."""
    while not WEBHOOK_STOP.is_set():
        try:
            if not deliver_one(WEBHOOK_STORE):
                WEBHOOK_STOP.wait(2.0)
        except Exception:
            log.exception("Webhook dispatcher encountered an unexpected error")
            WEBHOOK_STOP.wait(2.0)


def _execute_claimed_job(job_id: str, payload: dict[str, Any], lease_token: str | None = None) -> None:
    """Run a claimed task and commit its artifact only while its lease is owned."""
    artifact: Path | None = None
    completed = False
    try:
        if payload.get("job_type") == "workflow":
            workflow = WorkflowCreationRequest.model_validate({"title": payload.get("title"), "tasks": payload.get("tasks")})
            response = workflow_create(workflow, None)
        else:
            engine_type = payload["engine_type"]
            mode = payload.get("mode", "smart")
            if mode == "smart":
                prompt = payload.get("prompt", "")
                planned = plan_blueprint(engine_type, prompt)
                if planned and isinstance(planned.get("data"), dict):
                    title = planned.get("title") or prompt[:120]
                    data = planned["data"]
                elif engine_type in {"image", "video"}:
                    title, data = prompt[:120], {"prompt": prompt}
                else:
                    raise HTTPException(status_code=503, detail="AI planner could not produce a valid blueprint.")
                if engine_type == "video":
                    lowered = prompt.lower()
                    explicit_ai = any(term in lowered for term in (
                        "genuine ai video", "real ai video", "ai-generated video",
                        "text-to-video", "text to video", "ltx-2.3", "no slideshow",
                        "no ken burns", "ai video only",
                    ))
                    data = {**data, "require_ai_video": bool(payload.get("require_ai_video") or explicit_ai)}
            else:
                title, data = payload.get("title", "AURORA artifact"), payload.get("data", {})
            response = _render_artifact(
                engine_type, title, data, payload.get("theme"), bool(payload.get("allow_paid_inference", False))
            )

        artifact = Path(response.path).resolve()
        if not artifact.is_relative_to(OUTPUT_DIR.resolve()) or not artifact.is_file():
            raise RuntimeError("The engine did not return a managed, verified artifact.")
        size = artifact.stat().st_size
        headers = getattr(response, "headers", {})
        completed = JOB_STORE.complete(
            job_id=job_id,
            result_path=str(artifact),
            filename=getattr(response, "filename", None) or artifact.name,
            media_type=headers.get("content-type", "application/octet-stream"),
            size_bytes=size,
            provider=headers.get("x-aurora-provider"),
            artifact_status=headers.get("x-aurora-artifact-status", "generated"),
            duration_ms=int(headers.get("x-aurora-duration-ms", "0") or 0),
            lease_token=lease_token,
        )
    except HTTPException as exc:
        JOB_STORE.fail(job_id, str(exc.detail), lease_token=lease_token)
    except Exception as exc:  # do not leak request data or secrets into job status
        log.exception("Async creation job failed [%s]", job_id)
        JOB_STORE.fail(job_id, f"Creation failed ({type(exc).__name__}).", lease_token=lease_token)
    finally:
        if artifact is not None and not completed:
            safe_unlink(artifact)


def _execute_async_job(job_id: str) -> None:
    """Compatibility adapter for the built-in process-local executor."""
    payload = JOB_STORE.claim(job_id)
    if payload is not None:
        _execute_claimed_job(job_id, payload)


@app.on_event("startup")
def resume_creation_queue() -> None:
    """Resume queued jobs and start the persistent webhook dispatcher."""
    global WEBHOOK_THREAD
    WEBHOOK_STOP.clear()
    JOB_STORE.purge_expired()
    if JOB_DISPATCH_MODE == "inline":
        interrupted = JOB_STORE.fail_interrupted()
        if interrupted:
            log.warning("Marked %d interrupted inline jobs as failed", interrupted)
        for queued_job in JOB_STORE.queued_ids():
            JOB_EXECUTOR.submit(_execute_async_job, queued_job)
    else:
        log.info("Creation jobs are queued for the external worker process.")
    if WEBHOOK_THREAD is None or not WEBHOOK_THREAD.is_alive():
        WEBHOOK_THREAD = threading.Thread(target=_webhook_dispatch_loop, name="aurora-webhook-dispatcher", daemon=True)
        WEBHOOK_THREAD.start()


@app.on_event("shutdown")
def stop_webhook_dispatcher() -> None:
    """Stop the dispatcher cleanly during app shutdown and test-client teardown."""
    WEBHOOK_STOP.set()
    if WEBHOOK_THREAD is not None and WEBHOOK_THREAD.is_alive():
        WEBHOOK_THREAD.join(timeout=3)


@app.post("/api/v1/jobs", status_code=202)
def submit_creation_job(payload: AsyncCreationRequest, owner: str = Depends(guard)) -> dict:
    """Queue a single artifact or multi-engine workflow and return immediately."""
    request_data = payload.model_dump(mode="json")
    engine_label = "workflow" if payload.job_type == "workflow" else str(payload.engine_type)
    title = payload.title
    try:
        job_id = JOB_STORE.create(owner, request_data, title, engine_label)
    except OverflowError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": "30"}) from exc
    try:
        if JOB_DISPATCH_MODE == "inline":
            JOB_EXECUTOR.submit(_execute_async_job, job_id)
    except RuntimeError as exc:
        JOB_STORE.fail_queued(job_id, "The creation worker pool is unavailable.")
        raise HTTPException(status_code=503, detail="The creation worker pool is unavailable.") from exc
    return {
        "job_id": job_id,
        "state": "queued",
        "status_url": f"/api/v1/jobs/{job_id}",
        "download_url": f"/api/v1/jobs/{job_id}/download",
        "retention_hours": JOB_STORE.retention_seconds // 3600,
        "dispatch_mode": JOB_DISPATCH_MODE,
    }


@app.get("/api/v1/jobs/{job_id}")
def get_creation_job(job_id: str, owner: str = Depends(guard)) -> dict:
    """Read a job status only when it belongs to the authenticated tenant."""
    record = JOB_STORE.get(owner, job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Creation job not found.")
    result = {key: value for key, value in record.items() if key != "result_path"}
    result["status_url"] = f"/api/v1/jobs/{job_id}"
    if result["state"] == "completed":
        result["download_url"] = f"/api/v1/jobs/{job_id}/download"
    return result


@app.delete("/api/v1/jobs/{job_id}", status_code=202)
def cancel_creation_job(job_id: str, owner: str = Depends(guard)) -> dict:
    """Cancel a job that has not begun execution."""
    if JOB_STORE.cancel(owner, job_id):
        return {"job_id": job_id, "state": "cancelled"}
    existing = JOB_STORE.get(owner, job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Creation job not found.")
    raise HTTPException(status_code=409, detail=f"Only queued jobs can be cancelled; current state is {existing['state']}.")


@app.get("/api/v1/jobs/{job_id}/download")
def download_creation_job(job_id: str, owner: str = Depends(guard)) -> FileResponse:
    """Download a completed artifact owned by the requesting tenant."""
    record = JOB_STORE.get_download(owner, job_id)
    if record is None:
        existing = JOB_STORE.get(owner, job_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Creation job not found.")
        if existing["state"] != "completed":
            raise HTTPException(status_code=409, detail=f"Creation job is {existing['state']}.")
        raise HTTPException(status_code=410, detail="The generated artifact is no longer available.")
    artifact_path = record.get("result_path")
    if record.get("object_key"):
        if not getattr(JOB_STORE, "artifact_store", None):
            raise HTTPException(status_code=503, detail="Shared artifact storage is unavailable.")
        artifact_path = str(OUTPUT_DIR / ("download-" + uuid.uuid4().hex + ".bin"))
        try:
            JOB_STORE.artifact_store.download_file(record["object_key"], artifact_path)
        except Exception as exc:
            safe_unlink(Path(artifact_path))
            log.exception("Could not retrieve shared job artifact [%s]", job_id)
            raise HTTPException(status_code=503, detail="The generated artifact is temporarily unavailable.") from exc
    return FileResponse(
        path=artifact_path,
        media_type=record["media_type"] or "application/octet-stream",
        filename=record["filename"] or "aurora-artifact",
        headers={
            "X-Aurora-Engine": record["engine_type"],
            "X-Aurora-Artifact-Status": record["artifact_status"] or "generated",
            "X-Aurora-Provider": record["provider"] or "unknown",
            "X-Aurora-File-Size-Bytes": str(record["size_bytes"] or 0),
            "X-Request-ID": uuid.uuid4().hex[:12],
        },
        background=BackgroundTask(safe_unlink, Path(artifact_path)) if record.get("object_key") else None,
    )


@app.get("/api/v1/usage")
def tenant_usage(owner: str = Depends(guard)) -> dict:
    """Return aggregate job usage for the authenticated tenant only."""
    return JOB_STORE.usage(owner)


@app.post("/api/v1/create")
def create(request: CreationRequest, _: str = Depends(guard)) -> FileResponse:
    return _render_artifact(request.engine_type, request.title, request.data, request.theme, request.allow_paid_inference)


@app.post("/api/v1/workflow-create")
def workflow_create(req: WorkflowCreationRequest, _: str = Depends(guard)) -> FileResponse:
    """Build up to six artifacts sequentially and return one verified ZIP bundle.

    Each task retains the normal engine validation, concurrency limits, and
    per-request paid-inference approval. Generated code is packaged, never run.
    """
    bundle_path: Path | None = None
    staged_artifacts: list[Path] = []
    total_artifact_bytes = 0
    manifest: dict[str, Any] = {
        "workflow": "aurora-multi-artifact-v1",
        "title": req.title,
        "status": "completed",
        "artifacts": [],
    }
    try:
        bundle_path = Path(Validator.temp_path(".zip"))
        with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, task in enumerate(req.tasks, start=1):
                response = _render_artifact(
                    task.engine_type,
                    task.title,
                    task.data,
                    task.theme,
                    task.allow_paid_inference,
                )
                artifact_path = Path(response.path)
                staged_artifacts.append(artifact_path)
                suffix = artifact_path.suffix or ".bin"
                archive_name = f"{index:02d}_{make_slug(task.title)}{suffix}"
                size = artifact_path.stat().st_size
                if size > 50_000_000:
                    raise HTTPException(status_code=413, detail=f"Workflow artifact {index} exceeds the 50 MB per-file limit.")
                total_artifact_bytes += size
                if total_artifact_bytes > 100_000_000:
                    raise HTTPException(status_code=413, detail="Workflow outputs exceed the 100 MB total bundle limit.")
                archive.write(artifact_path, archive_name)
                manifest["artifacts"].append({
                    "index": index,
                    "engine": task.engine_type,
                    "title": task.title,
                    "file": archive_name,
                    "size_bytes": size,
                    "paid_inference_approved": task.allow_paid_inference,
                })
            archive.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2),
            )
        Validator.verify_file(str(bundle_path), ".zip", min_size_bytes=64)
        final_path = OUTPUT_DIR / f"{make_slug(req.title)}_{uuid.uuid4().hex[:8]}.zip"
        shutil.move(str(bundle_path), str(final_path))
        bundle_path = None
        return FileResponse(
            path=final_path,
            media_type="application/zip",
            filename=final_path.name,
            headers={
                "X-Aurora-Engine": "workflow",
                "X-Aurora-Artifact-Count": str(len(req.tasks)),
                "X-Aurora-File-Size-Bytes": str(final_path.stat().st_size),
            },
            background=BackgroundTask(safe_unlink, final_path),
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - keep failures sanitized at the API boundary
        log.exception("Multi-artifact workflow failed")
        raise HTTPException(
            status_code=500,
            detail="The creation workflow could not complete. No partial bundle was returned.",
        ) from exc
    finally:
        safe_unlink(bundle_path)
        for artifact_path in staged_artifacts:
            safe_unlink(artifact_path)


@app.post("/api/v1/smart-create")
def smart_create(req: SmartRequest, _: str = Depends(guard)) -> FileResponse:
    planned = plan_blueprint(req.engine_type, req.prompt)
    if planned and "data" in planned:
        title = planned.get("title") or req.prompt[:120]
        data = planned["data"]
    elif req.engine_type in {"image", "video"}:
        # Image and video can start directly from a prompt when structured planning is unavailable.
        title = req.prompt[:120]
        data = {"prompt": req.prompt}
    else:
        raise HTTPException(
            status_code=503,
            detail="AI planner could not generate a blueprint. Check provider keys or quotas.",
        )
    if req.engine_type == "video":
        prompt_text = req.prompt.lower()
        explicit_ai_video = any(term in prompt_text for term in (
            "genuine ai video", "real ai video", "ai-generated video",
            "text-to-video", "text to video", "ltx-2.3", "no slideshow",
            "no ken burns", "ai video only",
        ))
        data = {**data, "require_ai_video": bool(req.require_ai_video or explicit_ai_video)}
    return _render_artifact(req.engine_type, title, data, req.theme, req.allow_paid_inference)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
