"""Semantic checks for AI-planned creation blueprints.

These checks reject structurally incomplete plans before an expensive engine
starts. They are deliberately lightweight; each engine remains responsible
for its detailed validation and final artifact integrity.
"""
from __future__ import annotations

from typing import Any


def blueprint_issue(engine_type: str, data: Any) -> str | None:
    if not isinstance(data, dict):
        return "Blueprint data must be an object."

    if engine_type == "spreadsheet":
        rows = data.get("rows")
        if not isinstance(rows, list) or not rows:
            return "Spreadsheet plans need a non-empty rows list."
        value_key = str(data.get("value_key", "value"))
        if not any(
            isinstance(row, dict)
            and isinstance(row.get(value_key), (int, float))
            and not isinstance(row.get(value_key), bool)
            for row in rows
        ):
            return f"Spreadsheet rows need at least one numeric {value_key!r} value."

    elif engine_type == "presentation":
        slides = data.get("slides")
        if not isinstance(slides, list) or not 1 <= len(slides) <= 100:
            return "Presentation plans need between 1 and 100 slides."
        if any(not isinstance(slide, dict) or not str(slide.get("title", "")).strip() for slide in slides):
            return "Every presentation slide needs a title."

    elif engine_type == "document":
        sections = data.get("sections")
        if not isinstance(sections, list) or not 1 <= len(sections) <= 200:
            return "Document plans need between 1 and 200 sections."
        if any(not isinstance(section, dict) or not str(section.get("heading", "")).strip() for section in sections):
            return "Every document section needs a heading."

    elif engine_type == "design":
        kind = str(data.get("kind", "chart")).lower()
        if kind in {"banner", "poster"}:
            if not str(data.get("message", "")).strip():
                return "Banner designs need a non-empty message."
        elif kind in {"chart", "bar", "line", "pie"}:
            rows = data.get("rows")
            values = data.get("values")
            if not ((isinstance(rows, list) and rows) or (isinstance(values, list) and values)):
                return "Chart designs need rows or values."
        else:
            return f"Unsupported design kind in blueprint: {kind}."

    elif engine_type == "video":
        scenes = data.get("scenes")
        if not isinstance(scenes, list) or not 1 <= len(scenes) <= 12:
            return "Video plans need between 1 and 12 scenes."
        if any(
            not isinstance(scene, dict)
            or not str(scene.get("prompt") or scene.get("text") or "").strip()
            for scene in scenes
        ):
            return "Every video scene needs a visual prompt."

    elif engine_type == "code":
        files = data.get("files")
        if not isinstance(files, list) or not 1 <= len(files) <= 80:
            return "Code plans need between 1 and 80 source files."
        if any(
            not isinstance(item, dict)
            or not isinstance(item.get("path"), str)
            or not item["path"].strip()
            or not isinstance(item.get("content"), str)
            for item in files
        ):
            return "Every code file needs a path and text content."

    elif engine_type == "image":
        if not str(data.get("prompt", "")).strip():
            return "Image plans need a non-empty prompt."

    return None
