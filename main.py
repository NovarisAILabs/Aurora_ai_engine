"""AURORA Creation Engine - FastAPI entry point and Creation Orchestrator.

Configuration (all optional, via environment variables):

    AURORA_OUTPUT_DIR         where files are staged before download (falls back to the
                              system temp dir if not writable)
    AURORA_API_KEY            if set, POST /api/v1/create requires header ``X-API-Key``
    AURORA_RATE_LIMIT         requests per minute per client IP (default 20, 0 = off)
    AURORA_CORS_ORIGINS       comma separated origins (default "*")
    AURORA_RETENTION_MINUTES  stale staged files are purged at startup (default 60)
    AURORA_IMAGE_PROVIDERS    provider order, e.g. "huggingface,pollinations"
    HF_TOKEN                  enables the Hugging Face FLUX image provider
    LOG_LEVEL                 default INFO
"""

from __future__ import annotations

import hmac
import importlib
import logging
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.background import BackgroundTask

from core.runtime import (
    RateLimiter,
    env_int,
    make_slug,
    purge_stale,
    resolve_output_dir,
    safe_unlink,
)
from core.validator import ValidationError
from schemas import CreationRequest

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("aurora")

_ROOT = Path(__file__).resolve().parent
VERSION = "1.2.0"

# --------------------------------------------------------------------------- engines
# Engines are loaded one by one so a missing optional dependency (for example
# moviepy for video) disables only that engine instead of crashing the whole app.
ENGINE_SPECS: Dict[str, tuple] = {
    "spreadsheet": ("engines.spreadsheet", "SpreadsheetEngine"),
    "presentation": ("engines.presentation", "PresentationEngine"),
    "document": ("engines.document", "DocumentEngine"),
    "design": ("engines.design", "DesignEngine"),
    "image": ("engines.image", "ImageEngine"),
    "video": ("engines.video", "VideoEngine"),
}
# How many builds of each kind may run at once (protects small free-tier servers).
ENGINE_CONCURRENCY = {"video": 1, "image": 3}
DEFAULT_CONCURRENCY = 6

ENGINES: Dict[str, Any] = {}
UNAVAILABLE: Dict[str, str] = {}
SLOTS: Dict[str, threading.BoundedSemaphore] = {}

for _name, (_module, _class) in ENGINE_SPECS.items():
    try:
        ENGINES[_name] = getattr(importlib.import_module(_module), _class)()
        SLOTS[_name] = threading.BoundedSemaphore(ENGINE_CONCURRENCY.get(_name, DEFAULT_CONCURRENCY))
    except Exception as exc:  # noqa: BLE001 - we want to survive any import problem
        UNAVAILABLE[_name] = f"{type(exc).__name__}: {exc}"
        log.error("Engine '%s' failed to load and is disabled: %s", _name, UNAVAILABLE[_name])

# --------------------------------------------------------------------------- storage
OUTPUT_DIR = resolve_output_dir(os.getenv("AURORA_OUTPUT_DIR", "generated"))
purge_stale(OUTPUT_DIR, env_int("AURORA_RETENTION_MINUTES", 60) * 60)
log.info("Output directory: %s", OUTPUT_DIR)

MIME_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".mp4": "video/mp4",
}

API_KEY = os.getenv("AURORA_API_KEY", "").strip()
LIMITER = RateLimiter(env_int("AURORA_RATE_LIMIT", 20), 60)
EXPOSED_HEADERS = [
    "Content-Disposition",
    "X-Aurora-Engine",
    "X-Aurora-Duration-Ms",
    "X-Aurora-File-Size-Bytes",
    "X-Aurora-Provider",
    "X-Request-ID",
]

# --------------------------------------------------------------------------- app
app = FastAPI(
    title="AURORA Creation Engine",
    description=(
        "Hybrid modular backend: independent specialist engines (spreadsheet, "
        "presentation, document, design, image, video) built on a shared core "
        "for math, rendering, and validation."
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


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    log.info(
        "%s %s -> %s in %dms [%s]",
        request.method,
        request.url.path,
        response.status_code,
        (time.perf_counter() - started) * 1000,
        request_id,
    )
    return response


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    """Last line of defence: always answer with JSON and log the traceback."""
    request_id = getattr(request.state, "request_id", "-")
    log.exception("Unhandled error on %s [%s]", request.url.path, request_id)
    return JSONResponse(
        status_code=500,
        content={"detail": f"Internal error: {type(exc).__name__}: {exc}", "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def guard(request: Request) -> None:
    """Optional API-key check plus per-IP rate limiting for the create endpoint."""
    if API_KEY:
        supplied = request.headers.get("x-api-key", "")
        if not hmac.compare_digest(supplied.encode(), API_KEY.encode()):
            raise HTTPException(status_code=401, detail="Missing or invalid X-API-Key header.")
    ip = _client_ip(request)
    if not LIMITER.allow(ip):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please wait a moment and try again.",
            headers={"Retry-After": str(LIMITER.retry_after(ip))},
        )


# --------------------------------------------------------------------------- routes
@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    html_file = _ROOT / "index.html"
    if html_file.exists():
        return HTMLResponse(html_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>AURORA Creation Engine</h1><p>Visit <a href='/docs'>/docs</a></p>")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok" if ENGINES else "degraded",
        "service": "AURORA Creation Engine",
        "version": VERSION,
        "engines": sorted(ENGINES.keys()),
        "unavailable": UNAVAILABLE,
        "auth_required": bool(API_KEY),
        "image_provider_hf": bool(os.getenv("HF_TOKEN")),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/v1/create")
def create(request: CreationRequest, _: None = Depends(guard)) -> FileResponse:
    engine = ENGINES.get(request.engine_type)
    if engine is None:
        if request.engine_type in UNAVAILABLE:
            raise HTTPException(
                status_code=503,
                detail=f"Engine '{request.engine_type}' is unavailable on this server: "
                f"{UNAVAILABLE[request.engine_type]}",
            )
        raise HTTPException(status_code=400, detail=f"Unknown engine_type: {request.engine_type}")

    slot = SLOTS[request.engine_type]
    if not slot.acquire(timeout=2):
        raise HTTPException(
            status_code=503,
            detail=f"The {request.engine_type} engine is busy. Try again in a few seconds.",
            headers={"Retry-After": "10"},
        )

    started = time.perf_counter()
    temp_path: Path | None = None
    final_path: Path | None = None
    try:
        temp_path = Path(engine.build(request.title, request.data, request.theme))
        final_path = OUTPUT_DIR / f"{make_slug(request.title)}_{uuid.uuid4().hex[:8]}{engine.extension}"
        # shutil.move (unlike os.replace) also works across filesystems, e.g. /tmp -> /app.
        shutil.move(str(temp_path), str(final_path))
        size = final_path.stat().st_size
        provider = getattr(engine, "last_provider", None)
    except ValidationError as exc:
        safe_unlink(temp_path)
        safe_unlink(final_path)
        raise HTTPException(status_code=422, detail=f"Validation failed: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        log.exception("Engine '%s' failed", request.engine_type)
        safe_unlink(temp_path)
        safe_unlink(final_path)
        raise HTTPException(
            status_code=500, detail=f"Engine error: {type(exc).__name__}: {exc}"
        ) from exc
    finally:
        slot.release()

    headers = {
        "X-Aurora-Engine": request.engine_type,
        "X-Aurora-Duration-Ms": str(int((time.perf_counter() - started) * 1000)),
        "X-Aurora-File-Size-Bytes": str(size),
    }
    if provider:
        headers["X-Aurora-Provider"] = provider

    return FileResponse(
        path=final_path,
        media_type=MIME_TYPES.get(engine.extension, "application/octet-stream"),
        filename=final_path.name,
        headers=headers,
        # Files are one-shot downloads, so remove them once they've been sent.
        background=BackgroundTask(safe_unlink, final_path),
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
