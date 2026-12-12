"""AURORA Creation Engine - FastAPI entry point and Creation Orchestrator."""

from __future__ import annotations

import os
import sys
import time
import types
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict

# Automatically resolve core.* and engines.* whether in subfolders or at root
_ROOT = Path(__file__).resolve().parent
for _pkg in ("core", "engines"):
    _pkg_dir = _ROOT / _pkg
    if not _pkg_dir.is_dir() and _pkg not in sys.modules:
        _mod = types.ModuleType(_pkg)
        _mod.__path__ = [str(_ROOT)]
        sys.modules[_pkg] = _mod

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from core.validator import ValidationError
from engines.design import DesignEngine
from engines.document import DocumentEngine
from engines.image import ImageEngine
from engines.presentation import PresentationEngine
from engines.spreadsheet import SpreadsheetEngine
from engines.video import VideoEngine
from schemas import CreationRequest

app = FastAPI(
    title="AURORA Creation Engine",
    description=(
        "Hybrid modular backend: independent specialist engines (spreadsheet, "
        "presentation, document, design, image, video) built on a shared core "
        "for math, rendering, and validation."
    ),
    version="1.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ENGINES: Dict[str, any] = {
    "spreadsheet": SpreadsheetEngine(),
    "presentation": PresentationEngine(),
    "document": DocumentEngine(),
    "design": DesignEngine(),
    "image": ImageEngine(),
    "video": VideoEngine(),
}

OUTPUT_DIR = Path(os.getenv("AURORA_OUTPUT_DIR", "generated"))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

MIME_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".mp4": "video/mp4",
}


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": "AURORA Creation Engine",
        "version": "1.1.0",
        "engines": sorted(ENGINES.keys()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/v1/create")
def create(request: CreationRequest) -> FileResponse:
    engine = ENGINES.get(request.engine_type)
    if engine is None:
        raise HTTPException(status_code=400, detail=f"Unknown engine_type: {request.engine_type}")

    started = time.perf_counter()
    slug = "".join(ch if ch.isalnum() else "_" for ch in request.title.strip().lower())[:60] or "artifact"
    try:
        temp_path = engine.build(request.title, request.data, request.theme)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Validation failed: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Engine error: {exc}") from exc

    final_path = OUTPUT_DIR / f"{slug}_{uuid.uuid4().hex[:8]}{engine.extension}"
    os.replace(temp_path, final_path)

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    size = final_path.stat().st_size

    return FileResponse(
        path=final_path,
        media_type=MIME_TYPES.get(engine.extension, "application/octet-stream"),
        filename=final_path.name,
        headers={
            "X-Aurora-Engine": request.engine_type,
            "X-Aurora-Duration-Ms": str(elapsed_ms),
            "X-Aurora-File-Size-Bytes": str(size),
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
