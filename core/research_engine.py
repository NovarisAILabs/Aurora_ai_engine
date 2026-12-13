"""Multi-provider web research adapter with source provenance and deduplication.

This module does not invent citations or fetch arbitrary user-supplied URLs.
It searches through configured providers and returns their source records.
"""
from __future__ import annotations

import concurrent.futures
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

log = logging.getLogger("aurora.research")


class ResearchUnavailable(RuntimeError):
    pass


class ResearchProviderError(RuntimeError):
    pass


def configured_research_providers() -> list[str]:
    providers = []
    if os.getenv("TAVILY_API_KEY"):
        providers.append("tavily")
    if os.getenv("BRAVE_SEARCH_API_KEY"):
        providers.append("brave")
    if os.getenv("SERPAPI_API_KEY"):
        providers.append("serpapi")
    return providers


def _clean_result(provider: str, item: dict[str, Any]) -> dict[str, Any] | None:
    title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()[:400]
    url = str(item.get("url") or item.get("link") or "").strip()[:2048]
    snippet = re.sub(r"\s+", " ", str(item.get("content") or item.get("description") or item.get("snippet") or "")).strip()[:2500]
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc or not title or not url:
        return None
    canonical = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))
    try:
        score = float(item.get("score", 0.0))
    except (TypeError, ValueError):
        score = 0.0
    if score != score or score in (float("inf"), float("-inf")):
        score = 0.0
    return {
        "title": title,
        "url": url,
        "canonical_url": canonical,
        "snippet": snippet,
        "published_at": str(item.get("published_date") or item.get("date") or item.get("age") or "")[:80] or None,
        "provider_score": max(0.0, min(1.0, score)),
        "providers": [provider],
    }


def _search_tavily(query: str, count: int, timeout: int) -> list[dict[str, Any]]:
    response = requests.post(
        "https://api.tavily.com/search",
        json={"api_key": os.environ["TAVILY_API_KEY"], "query": query, "search_depth": "advanced",
              "max_results": count, "include_answer": False, "include_raw_content": False},
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.json()
    return [item for item in body.get("results", []) if isinstance(item, dict)]


def _search_brave(query: str, count: int, timeout: int) -> list[dict[str, Any]]:
    response = requests.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={"X-Subscription-Token": os.environ["BRAVE_SEARCH_API_KEY"], "Accept": "application/json"},
        params={"q": query, "count": count, "safesearch": "moderate"},
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.json()
    web = body.get("web", {}) if isinstance(body, dict) else {}
    return [item for item in web.get("results", []) if isinstance(item, dict)]


def _search_serpapi(query: str, count: int, timeout: int) -> list[dict[str, Any]]:
    response = requests.get(
        "https://serpapi.com/search.json",
        params={"engine": "google", "q": query, "num": count, "api_key": os.environ["SERPAPI_API_KEY"]},
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.json()
    return [item for item in body.get("organic_results", []) if isinstance(item, dict)]


def search(query: str, max_results: int = 10) -> dict[str, Any]:
    normalized = re.sub(r"\s+", " ", str(query or "")).strip()
    if not normalized:
        raise ValueError("A research query is required.")
    if len(normalized) > 500:
        raise ValueError("Research queries are limited to 500 characters.")
    count = max(1, min(int(max_results), 20))
    providers = configured_research_providers()
    if not providers:
        raise ResearchUnavailable(
            "No web research provider is configured. Set TAVILY_API_KEY, BRAVE_SEARCH_API_KEY or SERPAPI_API_KEY."
        )
    timeout = max(3, min(int(os.getenv("AURORA_RESEARCH_TIMEOUT", "15")), 40))
    workers = min(3, len(providers))
    calls = {"tavily": _search_tavily, "brave": _search_brave, "serpapi": _search_serpapi}
    results: list[dict[str, Any]] = []
    succeeded: list[str] = []
    errors: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(calls[name], normalized, count, timeout): name for name in providers}
        for future in concurrent.futures.as_completed(futures):
            provider = futures[future]
            try:
                items = future.result()
                succeeded.append(provider)
                for item in items:
                    clean = _clean_result(provider, item)
                    if clean:
                        results.append(clean)
            except Exception as exc:  # provider failures are isolated
                errors[provider] = type(exc).__name__
                log.warning("Research provider %s failed (%s)", provider, type(exc).__name__)

    merged: dict[str, dict[str, Any]] = {}
    for item in results:
        key = item["canonical_url"]
        if key not in merged:
            merged[key] = item
        else:
            current = merged[key]
            current["providers"] = sorted(set(current["providers"] + item["providers"]))
            if len(item["snippet"]) > len(current["snippet"]):
                current["snippet"] = item["snippet"]
            current["provider_score"] = max(current["provider_score"], item["provider_score"])
    if not succeeded:
        raise ResearchProviderError("All configured research providers failed. Check provider quotas and configuration.")
    ordered = sorted(
        merged.values(),
        key=lambda item: (len(item["providers"]), item["provider_score"], bool(item["snippet"])),
        reverse=True,
    )[:count]
    for item in ordered:
        item.pop("canonical_url", None)
    return {
        "query": normalized,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "providers_configured": providers,
        "providers_succeeded": sorted(succeeded),
        "provider_errors": errors,
        "source_count": len(ordered),
        "sources": ordered,
        "limitations": ["Search results are provider-supplied records, not independently fact-checked.", "Open and assess cited sources before relying on claims."],
    }
