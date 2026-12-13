"""Central specialist-engine registry shared by API, jobs and capability reporting."""
from __future__ import annotations

import importlib
import logging
import threading
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("aurora.engine_registry")


@dataclass(frozen=True)
class EngineDefinition:
    engine_id: str
    module: str
    class_name: str
    description: str
    output_type: str
    max_concurrency: int = 6


ENGINE_DEFINITIONS: tuple[EngineDefinition, ...] = (
    EngineDefinition("spreadsheet", "engines.spreadsheet", "SpreadsheetEngine", "Structured workbooks, formulas, charts and formatted data tables.", ".xlsx"),
    EngineDefinition("presentation", "engines.presentation", "PresentationEngine", "PowerPoint decks with speaker notes, embedded visuals and native slide transitions.", ".pptx"),
    EngineDefinition("document", "engines.document", "DocumentEngine", "DOCX and PDF reports with sections, tables and embedded visuals.", ".docx", 2),
    EngineDefinition("design", "engines.design", "DesignEngine", "Raster graphics, charts, banners, posters and visual compositions.", ".png"),
    EngineDefinition("image", "engines.image", "ImageEngine", "Provider-backed image creation and transformations.", ".png", 3),
    EngineDefinition("video", "engines.video", "VideoEngine", "Narrated multi-scene video rendering and configured AI-video routes.", ".mp4", 1),
    EngineDefinition("code", "engines.code_app", "CodeAppEngine", "Validated source project packaging; generated code is never executed by the service.", ".zip", 2),
)


class EngineRegistry:
    """Load engines independently and keep one concurrency gate per engine."""

    def __init__(self, definitions: tuple[EngineDefinition, ...] = ENGINE_DEFINITIONS) -> None:
        self.definitions = {item.engine_id: item for item in definitions}
        self.engines: dict[str, Any] = {}
        self.unavailable: dict[str, str] = {}
        self.slots: dict[str, threading.BoundedSemaphore] = {}

    def load(self) -> "EngineRegistry":
        for engine_id, definition in self.definitions.items():
            try:
                engine_class = getattr(importlib.import_module(definition.module), definition.class_name)
                self.engines[engine_id] = engine_class()
                self.slots[engine_id] = threading.BoundedSemaphore(definition.max_concurrency)
            except Exception as exc:  # isolate an optional engine's import failure
                self.unavailable[engine_id] = f"{type(exc).__name__}: {exc}"
                log.exception("Engine %s failed to load and is disabled", engine_id)
        return self

    def snapshot(self) -> dict[str, Any]:
        return {
            engine_id: {
                "status": "available" if engine_id in self.engines else "unavailable",
                "description": definition.description,
                "output_type": definition.output_type,
                "max_concurrency": definition.max_concurrency,
            }
            for engine_id, definition in self.definitions.items()
        }
