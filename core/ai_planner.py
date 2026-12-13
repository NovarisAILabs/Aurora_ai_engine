"""AURORA AI Planner — converts natural-language prompts into rich engine
blueprints, with ordered multi-provider failover (Groq -> Gemini -> Pollinations).

Each provider is tried in turn. A 429 (rate limit), timeout, missing key, or
malformed response moves to the next provider instead of failing the request.
"""

import json
import logging
import os
import requests

from core.blueprint_validator import blueprint_issue

logger = logging.getLogger("aurora.ai_planner")

SYSTEM_INSTRUCTIONS = {
    "spreadsheet": (
        'Return ONLY valid JSON: {"title": "...", "data": {"rows": [{"category": "...", "value": 100}], '
        '"category_key": "category", "value_key": "value", "formulas": {"Growth": "200 - 100"}}}. '
        "Generate realistic, accurate rows and numbers matching the user request."
    ),
    "presentation": (
        'Return ONLY valid JSON: {"title": "...", "data": {"subtitle": "...", '
        '"slides": [{"title": "...", "bullets": ["point 1", "point 2", "point 3"], "notes": "..."}]}}. '
        "Generate 4 to 6 detailed slides."
    ),
    "document": (
        'Return ONLY valid JSON: {"title": "...", "data": {"subtitle": "...", '
        '"sections": [{"heading": "...", "paragraphs": ["..."], "bullets": ["..."]}], '
        '"table": {"title": "...", "columns": ["item", "value"], "rows": [{"item": "...", "value": 100}]}, '
        '"value_key": "value"}}.'
    ),
    "design": (
        'Return ONLY valid JSON: {"title": "...", "data": {"kind": "chart", '
        '"rows": [{"category": "...", "value": 100}], "category_key": "category", "value_key": "value"}}.'
    ),
    "video": (
        'Return ONLY valid JSON: {"title": "...", "data": {"voice": "en-US-AriaNeural", '
        '"scenes": [{"prompt": "detailed visual image prompt", "narration": "spoken voiceover sentence"}]}}. '
        "Generate 3 engaging scenes."
    ),
    "code": (
        'Return ONLY valid JSON: {"title": "...", "data": {"files": [{"path": "index.html", "content": "..."}], '
        '"readme": "How to run this project"}}. Generate complete, working source files.'
    ),
}

# Confirm this model name against the current Gemini model list — Google retires
# model IDs over time.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

PROVIDERS = ("groq", "gemini", "pollinations")


def plan_blueprint(engine_type: str, user_prompt: str) -> dict | None:
    """Return an engine blueprint dict, or None if every provider fails."""
    if engine_type == "image":
        return {"engine_type": "image", "title": user_prompt[:60], "data": {"prompt": user_prompt}}

    sys_prompt = SYSTEM_INSTRUCTIONS.get(engine_type)
    if not sys_prompt:
        logger.warning("No system instructions for engine_type=%r", engine_type)
        return None

    # Validate each provider response before accepting it. A syntactically invalid
    # response must not prevent the next provider from being tried.
    provider_calls = (
        ("groq", _call_groq),
        ("gemini", _call_gemini),
        ("pollinations", _call_pollinations_text),
    )
    for provider_name, call_provider in provider_calls:
        try:
            raw = call_provider(sys_prompt, user_prompt)
        except Exception as exc:  # noqa: BLE001 - one provider must not block the others
            logger.warning("%s provider failed unexpectedly: %s", provider_name, type(exc).__name__)
            continue
        if not raw:
            continue
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict):
            logger.warning("%s returned a non-object or malformed blueprint; failing over", provider_name)
            continue
        if not isinstance(parsed.get("data"), dict):
            logger.warning("%s blueprint has no object-valued data; failing over", provider_name)
            continue
        issue = blueprint_issue(engine_type, parsed["data"])
        if issue:
            logger.warning("%s returned an unusable %s blueprint: %s; failing over", provider_name, engine_type, issue)
            continue
        parsed["engine_type"] = engine_type
        parsed["title"] = str(parsed.get("title") or user_prompt[:120])[:200]
        return parsed

    logger.error("All AI providers failed validation for engine_type=%r", engine_type)
    return None


def _parse_json(raw: str) -> dict | None:
    """Strict cleanup: strip markdown fences and isolate the JSON object."""
    try:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[1]
            cleaned = cleaned.rsplit("```", 1)[0]
        cleaned = cleaned.strip()
        # Trim any prose before/after the JSON object.
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end != -1:
            cleaned = cleaned[start : end + 1]
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:
        logger.warning("JSON parse error: %s", exc)
        return None


def _call_groq(sys_prompt: str, user_prompt: str) -> str | None:
    key = os.getenv("GROQ_API_KEY")
    if not key:
        logger.info("Groq skipped: GROQ_API_KEY not set")
        return None
    try:
        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.4,
            },
            timeout=25,
        )
        if r.status_code == 200:
            return r.json()["choices"][0]["message"]["content"]
        logger.warning("Groq returned HTTP %s — failing over", r.status_code)
    except requests.RequestException as exc:
        logger.warning("Groq request error: %s — failing over", exc)
    return None


def _call_gemini(sys_prompt: str, user_prompt: str) -> str | None:
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        logger.info("Gemini skipped: GEMINI_API_KEY not set")
        return None
    try:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={key}"
        )
        r = requests.post(
            url,
            json={"contents": [{"parts": [{"text": f"{sys_prompt}\n\nUser Request: {user_prompt}"}]}]},
            timeout=25,
        )
        if r.status_code == 200:
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        logger.warning("Gemini returned HTTP %s — failing over", r.status_code)
    except requests.RequestException as exc:
        logger.warning("Gemini request error: %s — failing over", exc)
    except (KeyError, IndexError) as exc:
        logger.warning("Gemini response shape unexpected: %s — failing over", exc)
    return None


def _call_pollinations_text(sys_prompt: str, user_prompt: str) -> str | None:
    """Last-resort provider: no API key required."""
    try:
        r = requests.post(
            "https://text.pollinations.ai/openai",
            json={
                "model": "openai",
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "response_format": {"type": "json_object"},
            },
            timeout=30,
        )
        if r.status_code == 200 and r.text:
            return r.text
        logger.warning("Pollinations returned HTTP %s", r.status_code)
    except requests.RequestException as exc:
        logger.warning("Pollinations request error: %s", exc)
    return None
