"""Public capability catalogue for the standalone AURORA Creation Engine."""
from __future__ import annotations

from typing import Any

CAPABILITIES: tuple[dict[str, Any], ...] = (
    {"id": "research", "name": "Research and discovery", "status": "partial", "configured": False, "engines": [], "endpoints": ["/api/v1/research/search", "/api/v1/research/pack"], "description": "Multi-provider source discovery with URL provenance and deduplication. Requires a configured search provider; source fact-checking is not automatic."},
    {"id": "software", "name": "Software and development", "status": "available", "engines": ["code"], "endpoints": ["/api/v1/smart-create", "/api/v1/create", "/api/v1/jobs"], "description": "Generate and package source projects; generated code is not executed by the service."},
    {"id": "data", "name": "Data and mathematics", "status": "available", "engines": ["spreadsheet", "design"], "endpoints": ["/api/v1/math/summarize", "/api/v1/math/evaluate", "/api/v1/create"], "description": "Spreadsheet creation, charting, safe arithmetic and descriptive statistics."},
    {"id": "agents", "name": "Agents and automation", "status": "partial", "engines": [], "endpoints": ["/api/v1/jobs", "/api/v1/workflow-create", "/api/v1/agents/tasks"], "description": "Tenant-scoped async jobs and bounded creation tasks with persistent, explicit approve/reject gates. General autonomous agents, schedules and external-account actions remain future work."},
    {"id": "documents", "name": "Documents and knowledge", "status": "available", "engines": ["document"], "endpoints": ["/api/v1/create", "/api/v1/smart-create", "/api/v1/jobs"], "description": "DOCX and PDF generation with structured sections, tables and optional visuals."},
    {"id": "productivity", "name": "Productivity and office", "status": "available", "engines": ["spreadsheet", "presentation", "document"], "endpoints": ["/api/v1/create", "/api/v1/workflow-create", "/api/v1/jobs"], "description": "Office artifacts and bounded multi-artifact workflows; calendar and mail integrations are not included."},
    {"id": "design", "name": "Design and creativity", "status": "available", "engines": ["design"], "endpoints": ["/api/v1/create", "/api/v1/smart-create"], "description": "PNG graphics, posters, banners, charts and visual compositions."},
    {"id": "image", "name": "Image intelligence", "status": "partial", "engines": ["image"], "endpoints": ["/api/v1/create", "/api/v1/media/upload", "/api/v1/media/inspect", "/api/v1/media/image-to-image"], "description": "Image generation depends on a reachable configured provider; media inspection and explicitly approved transformations are separate capabilities."},
    {"id": "video", "name": "Video intelligence", "status": "partial", "engines": ["video"], "endpoints": ["/api/v1/create", "/api/v1/smart-create", "/api/v1/media/image-to-video"], "description": "Narrated local motion/slideshow rendering is available; genuine AI video depends on a configured approved provider."},
    {"id": "audio", "name": "Audio and speech", "status": "partial", "engines": ["video"], "endpoints": ["/api/v1/audio/speech", "/api/v1/audio/transcribe", "/api/v1/media/upload"], "description": "Standalone speech synthesis and approval-gated speech recognition; voice synthesis and recognition depend on external services."},
    {"id": "multimodal", "name": "Multimodal intelligence", "status": "partial", "engines": ["image", "video"], "endpoints": ["/api/v1/media/upload", "/api/v1/media/inspect", "/api/v1/media/image-to-image", "/api/v1/media/image-to-video"], "description": "Image and video upload/inspection paths; broad cross-modal reasoning is not yet exposed."},
    {"id": "communication", "name": "Communication and support", "status": "partial", "engines": [], "endpoints": ["/api/v1/support/answer"], "description": "Source-grounded retrieval from caller-supplied knowledge; no persistent hosted chatbot or ticketing connector."},
    {"id": "integrations", "name": "API and integration", "status": "available", "engines": [], "endpoints": ["/openapi.json", "/docs", "/api/v1/capabilities", "/api/v1/providers", "/.well-known/mcp.json", "/mcp", "/api/v1/webhooks", "/api/v1/webhooks/deliveries"], "description": "Versioned HTTP API, OpenAPI schema, provider registry, tenant-scoped key support, usage visibility and an authenticated stateless MCP-compatible JSON-RPC tool endpoint. Python and Node.js SDKs are available; tenant-scoped signed HTTPS webhooks with durable retries are available when operator host allowlisting is configured. Async jobs can be processed by a separate leased worker process on a shared local persistent filesystem."},
    {"id": "education", "name": "Education and learning", "status": "partial", "engines": ["document", "presentation", "spreadsheet"], "endpoints": ["/api/v1/education/lesson", "/api/v1/education/quiz", "/api/v1/smart-create", "/api/v1/create", "/api/v1/jobs"], "description": "Lesson scaffolds, source-grounded practice prompts and educational artifacts; adaptive tutoring and curriculum verification are not included."},
    {"id": "business", "name": "Business and operations", "status": "available", "engines": ["spreadsheet", "document", "presentation", "design"], "endpoints": ["/api/v1/business/metrics", "/api/v1/workflow-create", "/api/v1/math/summarize", "/api/v1/jobs", "/api/v1/usage"], "description": "KPI change analysis from supplied data, reports, spreadsheets and charts; no CRM or ERP connectors."},
    {"id": "translation", "name": "Translation and language intelligence", "status": "partial", "configured": False, "engines": [], "endpoints": ["/api/v1/translate", "/api/v1/translate/batch", "/api/v1/translate/document", "/api/v1/translate/file", "/api/v1/translate/detect", "/api/v1/translate/languages"], "description": "Local language identification with Google/LibreTranslate detection fallback plus provider-backed translation through DeepL, Google Cloud Translation, LibreTranslate and Azure Translator. Language coverage depends on configured provider and language pair."},
)


def capability_snapshot(loaded_engines: set[str], research_configured: bool = False, translation_configured: bool = False) -> dict[str, Any]:
    items = []
    for item in CAPABILITIES:
        missing = sorted(set(item["engines"]) - loaded_engines)
        status = item["status"]
        if item["engines"] and missing and status == "available":
            status = "degraded"
        current = {**item, "status": status, "missing_engines": missing}
        if item["id"] == "research":
            current["configured"] = bool(research_configured)
        if item["id"] == "translation":
            current["configured"] = bool(translation_configured)
        items.append(current)
    return {
        "service": "AURORA Creation Engine",
        "catalogue_version": "3",
        "capability_count": len(items),
        "implemented_or_partial": sum(item["status"] in {"available", "partial", "degraded"} for item in items),
        "planned": sum(item["status"] == "planned" for item in items),
        "capabilities": items,
    }
