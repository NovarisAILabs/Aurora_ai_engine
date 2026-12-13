"""Small, source-grounded support-answer helper with no fabricated knowledge."""
from __future__ import annotations

import re
from typing import Any


def answer_from_knowledge(question: str, articles: list[dict[str, Any]], max_sources: int = 3) -> dict[str, Any]:
    query = re.findall(r"[\w'-]{2,}", str(question or "").casefold())
    if not query:
        raise ValueError("A support question is required.")
    if not articles or len(articles) > 200:
        raise ValueError("Supply between 1 and 200 knowledge entries.")
    scored = []
    query_terms = set(query)
    for index, article in enumerate(articles):
        if not isinstance(article, dict):
            continue
        title = str(article.get("title") or f"Knowledge item {index + 1}")[:200]
        content = re.sub(r"\s+", " ", str(article.get("content") or "")).strip()[:12000]
        if not content:
            continue
        terms = set(re.findall(r"[\w'-]{2,}", (title + " " + content).casefold()))
        overlap = query_terms & terms
        if overlap:
            score = len(overlap) / max(1, len(query_terms)) + min(len(overlap) / max(1, len(terms)), 0.15)
            scored.append((score, title, content, article.get("url")))
    scored.sort(key=lambda item: item[0], reverse=True)
    matches = scored[:max(1, min(int(max_sources), 5))]
    if not matches or matches[0][0] < 0.12:
        return {"answer": "I could not find a sufficiently relevant answer in the supplied knowledge base. Please add a relevant article or contact a human support agent.", "grounded": False, "sources": []}
    excerpts = [{"title": title, "excerpt": content[:900], "url": url, "relevance": round(score, 3)} for score, title, content, url in matches]
    return {"answer": "Here are the most relevant passages from the supplied knowledge base. Review the source excerpts before sending a final customer response.", "grounded": True, "sources": excerpts, "answer_mode": "retrieval_only"}
