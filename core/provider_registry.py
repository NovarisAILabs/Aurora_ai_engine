"""Non-secret provider configuration registry for AURORA specialist engines."""
from __future__ import annotations

import os
from typing import Any


def _enabled(*values: str) -> bool:
    return any(bool(os.getenv(value)) for value in values)


def provider_snapshot() -> dict[str, Any]:
    paid_allowed = os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() in {"1", "true", "yes"}
    items = [
        {"id": "groq", "category": "planning", "configured": _enabled("GROQ_API_KEY"), "engines": ["spreadsheet", "presentation", "document", "design", "video", "code"]},
        {"id": "gemini", "category": "planning", "configured": _enabled("GEMINI_API_KEY"), "engines": ["spreadsheet", "presentation", "document", "design", "video", "code"]},
        {"id": "pollinations_text", "category": "planning", "configured": True, "engines": ["spreadsheet", "presentation", "document", "design", "video", "code"]},
        {"id": "huggingface_image", "category": "image", "configured": _enabled("HF_TOKEN", "HF_TOKEN2"), "engines": ["image"]},
        {"id": "pollinations_image", "category": "image", "configured": True, "engines": ["image"]},
        {"id": "fal_image", "category": "image", "configured": _enabled("FAL_API_KEY", "FAL_KEY") and paid_allowed, "engines": ["image"], "requires_paid_approval": True},
        {"id": "huggingface_video", "category": "video", "configured": _enabled("HF_TOKEN", "HF_TOKEN2"), "engines": ["video"]},
        {"id": "fal_video", "category": "video", "configured": _enabled("FAL_API_KEY", "FAL_KEY") and paid_allowed, "engines": ["video"], "requires_paid_approval": True},
        {"id": "tavily", "category": "research", "configured": _enabled("TAVILY_API_KEY"), "engines": ["research"]},
        {"id": "brave_search", "category": "research", "configured": _enabled("BRAVE_SEARCH_API_KEY"), "engines": ["research"]},
        {"id": "serpapi", "category": "research", "configured": _enabled("SERPAPI_API_KEY"), "engines": ["research"]},
        {"id": "edge_tts", "category": "speech", "configured": True, "engines": ["video", "audio"]},
        {"id": "langdetect", "category": "language_detection", "configured": True, "engines": ["translation"]},
        {"id": "deepl", "category": "translation", "configured": _enabled("DEEPL_API_KEY"), "engines": ["translation"]},
        {"id": "google_translate", "category": "translation", "configured": _enabled("GOOGLE_TRANSLATE_API_KEY"), "engines": ["translation"]},
        {"id": "libretranslate", "category": "translation", "configured": _enabled("LIBRETRANSLATE_URL"), "engines": ["translation"]},
        {"id": "azure_translator", "category": "translation", "configured": _enabled("AZURE_TRANSLATOR_KEY"), "engines": ["translation"]},
        {"id": "groq_translation", "category": "translation", "configured": _enabled("GROQ_API_KEY"), "engines": ["translation"]},
        {"id": "gemini_translation", "category": "translation", "configured": _enabled("GEMINI_API_KEY"), "engines": ["translation"]},
    ]
    return {
        "providers": items,
        "configured_count": sum(bool(item["configured"]) for item in items),
        "paid_inference_allowed_server_side": paid_allowed,
        "secrets_exposed": False,
    }
