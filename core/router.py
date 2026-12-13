"""Deterministic task router and blueprint builder for planner outages.

This module does not pretend to be a generative model. It creates structured,
engine-valid starter blueprints for common requests when hosted planners fail.
Generated sample metrics are explicitly marked as illustrative.
"""
from __future__ import annotations

import re
from typing import Any

SUPPORTED = {"spreadsheet", "presentation", "document", "design", "video", "code"}


def _clean(prompt: str) -> str:
    return re.sub(r"\\s+", " ", str(prompt or "")).strip()[:2000]


def _subject(prompt: str) -> str:
    value = _clean(prompt)
    value = re.sub(r"^(please\\s+)?(create|make|build|generate|design|prepare|write)\\s+", "", value, flags=re.I)
    value = re.sub(r"^(a|an|the)\\s+", "", value, flags=re.I)
    return value[:120] or "AURORA project"


def _document(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    return {
        "engine_type": "document",
        "title": subject[:100].title(),
        "data": {
            "subtitle": "A structured project overview",
            "format": "pdf" if "pdf" in prompt.lower() else "docx",
            "sections": [
                {"heading": "Executive overview", "paragraphs": [
                    f"This document presents {subject}. It is organised to explain the purpose, major capabilities, intended users and practical value.",
                    "This is a locally structured draft. Verify project-specific facts, figures and claims before external publication."
                ], "bullets": ["Purpose and intended outcome", "Core capabilities and user value", "Implementation considerations"]},
                {"heading": "Key capabilities", "paragraphs": [
                    "Describe each capability in terms of the user problem it solves, the workflow it supports and the expected output."
                ], "bullets": ["Clear user workflow", "Consistent output quality", "Validation and error reporting"]},
                {"heading": "Delivery and quality", "paragraphs": [
                    "A reliable delivery process should validate content, verify the generated file, disclose unavailable services and preserve a clear record of the generation method."
                ], "bullets": ["Review content for accuracy", "Test the deliverable", "Record assumptions and limitations"]},
                {"heading": "Next steps", "paragraphs": [
                    "Replace illustrative wording with approved project details, assign owners and confirm measurable acceptance criteria."
                ], "bullets": ["Confirm requirements", "Review and approve content", "Publish the final version"]}
            ]
        },
        "planning_provider": "local-router",
        "planning_fallback": True
    }


def _presentation(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    slides = [
        ("Introducing the project", [f"What {subject} is", "The problem it is designed to solve", "Who it is designed to help"]),
        ("The user experience", ["Start with a clear request", "Choose the required output or workflow", "Review and download the completed result"]),
        ("Core capabilities", ["Document and presentation creation", "Visual design, charts and image workflows", "Video and software project workflows"]),
        ("How the system works", ["Understand the request", "Route it to a specialist engine", "Generate, validate and package the artifact"]),
        ("Quality and trust", ["Validate the output before delivery", "Show the real provider and generation method", "Never label a placeholder as a completed AI result"]),
        ("Roadmap and next steps", ["Improve reliability and provider availability", "Expand integrations and automation", "Measure quality using real user tasks"])
    ]
    return {
        "engine_type": "presentation",
        "title": subject[:100].title(),
        "data": {"subtitle": "Project launch overview", "slides": [
            {"title": title, "bullets": bullets, "notes": f"Present this section clearly. Confirm all product-specific claims about {subject} before presenting."}
            for title, bullets in slides
        ]},
        "planning_provider": "local-router",
        "planning_fallback": True
    }


def _design(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    # These are sample values, never real account analytics.
    rows = [
        {"category": "Jan", "value": 120}, {"category": "Feb", "value": 165},
        {"category": "Mar", "value": 190}, {"category": "Apr", "value": 240},
        {"category": "May", "value": 285}, {"category": "Jun", "value": 330}
    ]
    return {
        "engine_type": "design",
        "title": subject[:100].title(),
        "data": {"kind": "chart", "rows": rows, "category_key": "category", "value_key": "value",
                 "caption": "Illustrative sample data — replace with verified analytics"},
        "planning_provider": "local-router",
        "planning_fallback": True,
        "data_notice": "Illustrative sample values; not actual user analytics."
    }


def _spreadsheet(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    rows = [
        {"category": "Jan", "value": 120}, {"category": "Feb", "value": 165},
        {"category": "Mar", "value": 190}, {"category": "Apr", "value": 240},
        {"category": "May", "value": 285}, {"category": "Jun", "value": 330}
    ]
    return {
        "engine_type": "spreadsheet",
        "title": subject[:100].title(),
        "data": {"rows": rows, "category_key": "category", "value_key": "value",
                 "notes": "Illustrative sample values; replace with verified data."},
        "planning_provider": "local-router",
        "planning_fallback": True,
        "data_notice": "Illustrative sample values; not actual user analytics."
    }


def _video(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    scenes = [
        {"prompt": f"Cinematic opening visual introducing {subject}, premium lighting and clean composition",
         "narration": f"Welcome. This is {subject}. Discover a new way to turn ideas into useful results.", "duration": 4},
        {"prompt": f"Showcase montage representing the main features of {subject}, polished motion graphics",
         "narration": "Explore the tools, creative workflows and practical capabilities designed to help you get things done.", "duration": 4},
        {"prompt": f"Confident closing hero shot for {subject}, elegant title treatment and clear call to action",
         "narration": "Your next idea starts here. Thank you for being part of the journey.", "duration": 4}
    ]
    return {
        "engine_type": "video", "title": subject[:100].title(),
        "data": {"voice": "en-US-AriaNeural", "scenes": scenes, "transition": "fade"},
        "planning_provider": "local-router", "planning_fallback": True
    }


def _code(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    title = subject[:80].title()
    safe_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_title}</title><style>
:root{{--bg:#07111f;--panel:#101f33;--ink:#edf5ff;--muted:#a8bad0;--accent:#68d5ff}}
*{{box-sizing:border-box}}body{{margin:0;background:radial-gradient(circle at 80% 0,#15395a,var(--bg) 48%);color:var(--ink);font:16px system-ui,sans-serif}}
main{{max-width:1100px;margin:auto;padding:8vh 24px}}nav{{display:flex;justify-content:space-between;color:var(--muted)}}
.hero{{padding:12vh 0 8vh}}h1{{font-size:clamp(2.5rem,7vw,5.5rem);line-height:1.02;margin:18px 0}}p{{color:var(--muted);line-height:1.7;max-width:680px}}
a.button{{display:inline-block;margin-top:20px;padding:13px 20px;border-radius:30px;background:var(--accent);color:#06111e;text-decoration:none;font-weight:700}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}}article{{background:var(--panel);padding:24px;border:1px solid #28415b;border-radius:18px}}
</style></head><body><main><nav><strong>✦ {safe_title}</strong><span>INDEPENDENT • CREATIVE • READY</span></nav>
<section class="hero"><p>IDEAS INTO REALITY</p><h1>{safe_title}</h1><p>A clean, responsive starting point for your project. Replace this copy with your approved product story, services and contact details.</p><a class="button" href="#features">Explore the project</a></section>
<section id="features" class="cards"><article><h2>Thoughtful design</h2><p>A clear interface that works across mobile, tablet and desktop screens.</p></article><article><h2>Useful features</h2><p>Present the workflows and tools that make this project valuable.</p></article><article><h2>Built to grow</h2><p>Extend this starter with real data, integrations and tested functionality.</p></article></section>
</main></body></html>"""
    return {
        "engine_type": "code", "title": title,
        "data": {"files": [{"path": "index.html", "content": html}],
                 "readme": f"# {title}\n\nResponsive HTML/CSS starter generated by AURORA's local router. Replace placeholder copy and add verified product details before publishing."},
        "planning_provider": "local-router", "planning_fallback": True
    }


def route_creation(engine_type: str, user_prompt: str) -> dict[str, Any] | None:
    """Build a valid, honest local blueprint for supported non-image tasks."""
    prompt = _clean(user_prompt)
    if not prompt or engine_type not in SUPPORTED:
        return None
    builders = {
        "document": _document, "presentation": _presentation,
        "design": _design, "spreadsheet": _spreadsheet,
        "video": _video, "code": _code,
    }
    return builders[engine_type](prompt)
