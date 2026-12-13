"""Public capability catalogue for the standalone AURORA Creation Engine.

Statuses describe what this deployment can actually do today:
available = implemented engine/API path; partial = useful subset exists;
planned = catalogued but no production implementation is exposed.
"""
from __future__ import annotations

from typing import Any

CAPABILITIES: tuple[dict[str, Any], ...] = (
    {"id": "research", "name": "Research and discovery", "status": "planned", "engines": [], "endpoints": [], "description": "Deep research, source retrieval, fact checking and citation verification."},
    {"id": "software", "name": "Software and development", "status": "available", "engines": ["code"], "endpoints": ["/api/v1/smart-create", "/api/v1/create"], "description": "Generate and package source projects; generated code is not executed by the service."},
    {"id": "data", "name": "Data and mathematics", "status": "partial", "engines": ["spreadsheet", "design"], "endpoints": ["/api/v1/math/summarize", "/api/v1/math/evaluate"], "description": "Spreadsheet generation, charting, safe arithmetic and descriptive statistics; no forecasting claim."},
    {"id": "agents", "name": "Agents and automation", "status": "planned", "engines": [], "endpoints": [], "description": "Multi-step task execution, approvals, schedules and webhooks."},
    {"id": "documents", "name": "Documents and knowledge", "status": "available", "engines": ["document"], "endpoints": ["/api/v1/create", "/api/v1/smart-create"], "description": "DOCX and PDF generation with structured sections, tables and optional visuals."},
    {"id": "productivity", "name": "Productivity and office", "status": "partial", "engines": ["spreadsheet", "presentation", "document"], "endpoints": ["/api/v1/create", "/api/v1/workflow-create"], "description": "Office artifacts and bounded multi-artifact workflows; no calendar or mail integrations yet."},
    {"id": "design", "name": "Design and creativity", "status": "available", "engines": ["design"], "endpoints": ["/api/v1/create", "/api/v1/smart-create"], "description": "PNG graphics, posters, banners and charts."},
    {"id": "image", "name": "Image intelligence", "status": "partial", "engines": ["image"], "endpoints": ["/api/v1/create", "/api/v1/media/upload", "/api/v1/media/inspect", "/api/v1/media/image-to-image"], "description": "Image generation depends on a reachable configured provider; media inspection and approved transformations are separate capabilities."},
    {"id": "video", "name": "Video intelligence", "status": "partial", "engines": ["video"], "endpoints": ["/api/v1/create", "/api/v1/smart-create", "/api/v1/media/image-to-video"], "description": "Local motion/slideshow rendering is available; genuine AI video depends on a configured and approved provider."},
    {"id": "audio", "name": "Audio and speech", "status": "partial", "engines": ["video"], "endpoints": ["/api/v1/smart-create"], "description": "Narration can be included in supported video workflows; no standalone audio API is exposed yet."},
    {"id": "multimodal", "name": "Multimodal intelligence", "status": "partial", "engines": ["image", "video"], "endpoints": ["/api/v1/media/upload", "/api/v1/media/inspect", "/api/v1/media/image-to-image", "/api/v1/media/image-to-video"], "description": "Image and video inputs have bounded media-reference workflows; broad cross-modal reasoning is not yet exposed."},
    {"id": "communication", "name": "Communication and support", "status": "planned", "engines": [], "endpoints": [], "description": "Customer-support agents, chatbots and shared knowledge assistants."},
    {"id": "integrations", "name": "API and integration", "status": "available", "engines": [], "endpoints": ["/openapi.json", "/docs", "/api/v1/capabilities"], "description": "Versioned HTTP API and OpenAPI schema for independent clients; SDKs, webhooks and MCP server remain future work."},
    {"id": "education", "name": "Education and learning", "status": "partial", "engines": ["document", "presentation", "spreadsheet"], "endpoints": ["/api/v1/smart-create", "/api/v1/create"], "description": "Create learning materials and educational artifacts; no adaptive tutoring engine yet."},
    {"id": "business", "name": "Business and operations", "status": "partial", "engines": ["spreadsheet", "document", "presentation", "design"], "endpoints": ["/api/v1/workflow-create", "/api/v1/math/summarize"], "description": "Reports, operational spreadsheets and charts; no CRM, billing or ERP integrations yet."},
)


def capability_snapshot(loaded_engines: set[str]) -> dict[str, Any]:
    items = []
    for item in CAPABILITIES:
        missing = sorted(set(item["engines"]) - loaded_engines)
        status = item["status"]
        if item["engines"] and missing and status == "available":
            status = "degraded"
        items.append({**item, "status": status, "missing_engines": missing})
    return {
        "service": "AURORA Creation Engine",
        "catalogue_version": "1",
        "capability_count": len(items),
        "implemented_or_partial": sum(item["status"] in {"available", "partial", "degraded"} for item in items),
        "planned": sum(item["status"] == "planned" for item in items),
        "capabilities": items,
    }
