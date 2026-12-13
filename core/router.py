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
    return re.sub(r"\s+", " ", str(prompt or "")).strip()[:2000]


def _subject(prompt: str) -> str:
    value = _clean(prompt)
    value = re.sub(r"^(please\s+)?(create|make|build|generate|design|prepare|write)\s+", "", value, flags=re.I)
    value = re.sub(r"^(a|an|the)\s+", "", value, flags=re.I)
    return value[:120] or "AURORA project"


def _document(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    is_aurora = "aurora" in prompt.lower()
    if is_aurora:
        sections = [
            {"heading": "Executive overview", "paragraphs": [
                "AURORA Creation Engine is a standalone, modular creation platform. Applications can use it through its HTTP API without depending on the AURORA Personal Intelligence app.",
                "Its purpose is to turn structured requests and natural-language prompts into validated downloadable artifacts, with provider and generation-method information kept explicit."
            ], "bullets": ["Independent service and API", "Seven specialist creation engines", "Shared orchestration, validation and output delivery"]},
            {"heading": "Specialist creation engines", "paragraphs": [
                "Each engine focuses on a deliverable type while sharing common request contracts, provider handling and artifact validation."
            ], "bullets": ["Spreadsheets: formatted workbooks, formulas and charts", "Presentations: PowerPoint slides, speaker notes, embedded visuals and transitions", "Documents: DOCX and PDF reports with tables and images", "Design and image: PNG graphics and provider-backed image generation", "Video: narrated scenes and local motion rendering, with separate configured AI-video routes", "Code: source project validation and ZIP packaging without executing generated code"]},
            {"heading": "Shared platform services", "paragraphs": [
                "A central engine registry publishes engine availability and concurrency limits. A provider registry reports configured integrations without exposing keys. A tenant-scoped asynchronous job service supports status polling, queued cancellation, artifact download and bounded multi-engine workflows."
            ], "bullets": ["Validated request contracts", "Verified artifact signatures and file sizes", "Tenant-owned jobs and usage visibility", "Research source discovery through configured providers"]},
            {"heading": "Quality, safety and transparency", "paragraphs": [
                "Provider outages must produce clear failures rather than falsely labelled outputs. Local-router results are deterministic templates, not generative-model outputs. Search results retain source provenance but are not independently fact-checked by the engine.",
                "Paid image and video inference remains disabled unless both the operator and the individual request explicitly approve it."
            ], "bullets": ["No fabricated research citations", "No synthetic user analytics presented as actual metrics", "Generated code is packaged, not run", "Local slideshow video is not represented as genuine AI video"]},
            {"heading": "Integration and deployment", "paragraphs": [
                "The service exposes OpenAPI documentation and Python and Node.js SDKs. AURORA Personal Intelligence can call the Creation Engine like any other authorised client. Other developers can integrate independently using the same API contracts.",
                "The current asynchronous executor and SQLite job store are intended for a single service process with persistent local storage. Distributed queues, cross-replica usage accounting and outbound webhooks remain future platform work."
            ], "bullets": ["Configure tenant API-key hashes and restricted CORS origins", "Use persistent storage for job state and artifacts", "Configure only the provider credentials required by each deployment", "Monitor health, readiness, provider status and aggregate metrics"]},
        ]
    else:
        sections = [
            {"heading": "Executive overview", "paragraphs": [
                f"This document provides a structured draft about {subject}. Replace bracketed guidance with verified details before publication.",
                "This local fallback is a content scaffold, not a claim that a generative model authored or verified the document."
            ], "bullets": ["Purpose and intended outcome", "Audience and scope", "Decisions or actions required"]},
            {"heading": "Background and requirements", "paragraphs": [
                "Explain the current situation, the need being addressed and the constraints that shape the work."
            ], "bullets": ["Current context", "Key requirements", "Assumptions that need confirmation"]},
            {"heading": "Approach and delivery", "paragraphs": [
                "Describe the proposed method, the people or systems involved, and how progress and quality will be assessed."
            ], "bullets": ["Implementation stages", "Resources and responsibilities", "Validation and review checkpoints"]},
            {"heading": "Risks and next steps", "paragraphs": [
                "Record unresolved questions, material risks and the next actions needed to move from draft to approved deliverable."
            ], "bullets": ["Verify facts and figures", "Assign action owners", "Set measurable acceptance criteria"]},
        ]
    return {
        "engine_type": "document",
        "title": "AURORA Creation Engine Overview" if is_aurora else subject[:100].title(),
        "data": {
            "subtitle": "Standalone platform overview" if is_aurora else "Structured working draft",
            "format": "pdf" if "pdf" in prompt.lower() else "docx",
            "sections": sections,
        },
        "planning_provider": "local-router",
        "planning_fallback": True
    }
def _presentation(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    wants_visuals = any(word in prompt.lower() for word in ("image", "images", "picture", "pictures", "photo", "photos", "visual"))
    is_aurora = "aurora" in prompt.lower()
    if is_aurora:
        slides = [
            ("Introducing AURORA Creation Engine", ["A standalone creation platform with specialist engines", "Turn natural-language requests into validated deliverables", "Use it directly or connect through its versioned API"]),
            ("One platform, specialist engines", ["Documents and PDF reports", "Spreadsheets, presentations and data charts", "Design, image, video and software project workflows"]),
            ("Documents and productivity", ["Create structured DOCX and PDF documents", "Build spreadsheets with data and formulas", "Generate presentations with speaker notes and native slide transitions"]),
            ("Visual creation", ["Create banners, posters and charts", "Generate requested images through configured image providers", "Place generated visuals into supported documents and presentations"]),
            ("Video and software workflows", ["Create motion-based video and narrated scenes", "Genuine AI video depends on an available approved video provider", "Package responsive web and software project source files"]),
            ("Independent API platform", ["Use the Creation Engine without the AURORA Personal Intelligence app", "Connect other applications through the HTTP API and OpenAPI schema", "Validate outputs and disclose the actual provider and generation method"]),
            ("Built around trust and quality", ["Validate artifacts before delivery", "Keep paid inference disabled unless explicitly approved", "Show clear errors when a provider is unavailable"]),
            ("What comes next", ["Expand research, automation and integration capabilities", "Add SDKs, webhooks and durable asynchronous jobs", "Measure quality against real user tasks before declaring features production-ready"])
        ]
        visuals = [
            {"prompt": "Premium cinematic hero image for AURORA Creation Engine, abstract luminous aurora ribbons flowing through a sophisticated digital creative workspace, deep navy and teal palette, no text, widescreen 16:9", "caption": "AURORA Creation Engine"},
            {"prompt": "Editorial still life of professional documents, spreadsheets and presentation slides on a clean modern desk, sophisticated lighting, no readable text, widescreen 16:9", "caption": "Documents and productivity"},
            {"prompt": "High-end creative studio showing digital illustration, abstract graphic design and image-generation canvases, vibrant but refined composition, no text, widescreen 16:9", "caption": "Visual creation"},
            {"prompt": "Cinematic video editing timeline beside a modern responsive web development workspace, polished dark interface, no readable text, widescreen 16:9", "caption": "Video and software workflows"}
        ]
        for index, visual in zip((0, 2, 3, 4), visuals):
            slides[index] = (slides[index][0], slides[index][1], visual)
    else:
        slides = [
            ("Introducing the project", [f"What {subject} is", "The problem it is designed to solve", "Who it is designed to help"]),
            ("The user experience", ["Start with a clear request", "Choose the required output or workflow", "Review and download the completed result"]),
            ("Core capabilities", ["Define the main capabilities", "Explain the value of each capability", "Show how the workflows fit together"]),
            ("How the system works", ["Understand the request", "Route it to a specialist engine", "Generate, validate and package the artifact"]),
            ("Quality and trust", ["Validate the output before delivery", "Show the real provider and generation method", "Disclose limitations and unavailable services"]),
            ("Roadmap and next steps", ["Confirm the requirements", "Prioritise the next capabilities", "Measure quality using real user tasks"])
        ]
        if wants_visuals:
            slides[0] = (slides[0][0], slides[0][1], {"prompt": f"Professional cinematic hero visual representing {subject}, polished editorial composition, no text, widescreen 16:9", "caption": subject})
    slide_data = []
    for item in slides:
        title, bullets = item[0], item[1]
        spec = {"title": title, "bullets": bullets, "notes": f"Present this section clearly. Confirm all product-specific claims about {subject} before presenting."}
        if len(item) > 2 and wants_visuals or (is_aurora and len(item) > 2):
            spec["images"] = [item[2]]
        slide_data.append(spec)
    return {
        "engine_type": "presentation",
        "title": "AURORA Creation Engine Launch" if is_aurora else subject[:100].title(),
        "data": {"subtitle": "Independent creation platform", "transition": "fade", "slides": slide_data},
        "planning_provider": "local-router",
        "planning_fallback": True
    }

def _design(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    lowered = prompt.lower()
    wants_chart = any(word in lowered for word in ("chart", "graph", "analytics", "statistics", "trend", "monthly users"))
    if wants_chart:
        # No real user metrics were supplied. Zero values are an editable template,
        # explicitly labelled so no one mistakes the output for actual analytics.
        rows = [{"category": month, "value": 0} for month in (
            "Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
        )]
        return {
            "engine_type": "design",
            "title": "Monthly User Tracking Template" if "user" in lowered else subject[:100].title(),
            "data": {
                "kind": "chart",
                "rows": rows,
                "category_key": "category",
                "value_key": "value",
                "caption": "EDITABLE TEMPLATE • zeros are placeholders, not actual analytics • replace with verified data",
            },
            "planning_provider": "local-router",
            "planning_fallback": True,
            "data_notice": "No source data was supplied. All zero values are editable placeholders, not actual analytics.",
        }

    is_command_center = any(word in lowered for word in ("command center", "dashboard", "control center"))
    label = "AURORA COMMAND CENTER" if is_command_center else subject[:80].upper()
    return {
        "engine_type": "design",
        "title": "AURORA Command Center Concept" if is_command_center else subject[:100].title(),
        "data": {
            "kind": "poster" if is_command_center else "banner",
            "message": label,
            "caption": "STATIC GRAPHIC CONCEPT • not an interactive dashboard" if is_command_center else "Static design draft",
        },
        "planning_provider": "local-router",
        "planning_fallback": True,
        "data_notice": "This is a static PNG design. It is not an interactive application interface.",
    }
def _spreadsheet(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    lowered = prompt.lower()
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    rows = [{"category": month, "value": 0} for month in months]
    metric = "users" if "user" in lowered else "value"
    return {
        "engine_type": "spreadsheet",
        "title": "Monthly User Tracking Template" if "user" in lowered else subject[:100].title(),
        "data": {
            "rows": rows,
            "category_key": "category",
            "value_key": "value",
            "formulas": {
                "Total": "0",
                "Average": "0",
            },
            "notes": f"EDITABLE TEMPLATE: monthly {metric} values are zero placeholders because no source data was supplied. Replace them with verified figures before using the totals or chart.",
            "chart": {"type": "line", "title": "Monthly tracking", "labels": months, "series": [0] * 12},
        },
        "planning_provider": "local-router",
        "planning_fallback": True,
        "data_notice": "Template only; zero values are placeholders, not actual metrics.",
    }
def _video(prompt: str) -> dict[str, Any]:
    subject = _subject(prompt)
    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\b", prompt, flags=re.I)
    requested = int(round(float(match.group(1)))) if match else 12
    total_duration = max(2, min(requested, 90))
    scene_count = min(3, max(1, (total_duration + 29) // 30), max(1, total_duration // 2))
    quotient, remainder = divmod(total_duration, scene_count)
    durations = [quotient + (1 if index < remainder else 0) for index in range(scene_count)]
    templates = [
        (f"Cinematic opening visual introducing {subject}, premium lighting and clean composition",
         f"Welcome. This is {subject}. Discover a new way to turn ideas into useful results."),
        (f"Showcase montage representing the main features of {subject}, polished motion graphics",
         "Explore the tools, creative workflows and practical capabilities designed to help you get things done."),
        (f"Confident closing hero shot for {subject}, elegant title treatment and clear call to action",
         "Your next idea starts here. Thank you for being part of the journey."),
    ]
    scenes = [
        {"prompt": templates[index][0], "narration": templates[index][1], "duration": durations[index]}
        for index in range(scene_count)
    ]
    return {
        "engine_type": "video", "title": subject[:100],
        "data": {"voice": "en-US-AriaNeural", "scenes": scenes, "transition": "fade"},
        "planning_provider": "local-router", "planning_fallback": True,
        "duration_notice": f"Planned scene duration totals {total_duration} seconds. Rendering mode depends on the configured video provider."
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
