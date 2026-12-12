# Project memory

## Product intent & audience

- **AURORA Creation Engine**: modular Python FastAPI backend that generates downloadable office/graphics files from JSON payloads. Deployable to GitHub or Hugging Face Spaces; audience interacts via API (`/docs` UI, curl).
- Hybrid architecture: four independent specialist engines on a shared core (math, validation).
- Deliverables: `/api/v1/create` POST (accepts `engine_type`, `title`, `data`, `theme`), `/health` GET, `README.md` with sample payloads, `requirements.txt`, `Dockerfile` (port follows HF Spaces standard).
- Supported engines and libraries: spreadsheet → openpyxl (.xlsx), presentation → python-pptx (.pptx), document → python-docx (.docx), design → Pillow (.png).

## Brand personality & voice

- "AURORA" naming suggests polished, creator-focused tooling; communicate like a reliable engine: precise, capability-focused, clean.

## Visual design & UX direction

- Developer-facing UX: FastAPI built-in `/docs` page is the primary testing interface; README sample payloads designed to paste-and-execute.
- Generated files carry branded styling per `theme` (applies to spreadsheets, decks, docs, and PNG charts).
- Design engine supports chart modes (bar, line, pie) and a banner mode; banners must not require chart values.

## Decisions, constraints & rationale

- Project now uses a flat root layout: `main.py`, `schemas.py`, `requirements.txt`, `Dockerfile`, `README.md`, and `core/` + `engines/` folders all live at the top level; the former `aurora-creation-engine/` nesting was removed (server verified working from new layout: health check + a file-creation request passed, test outputs cleaned up).
- Engine folder layout per spec: `main.py` (orchestrator), `schemas.py` (Pydantic contracts), `core/math_engine.py` + `core/validator.py`, `engines/{spreadsheet,presentation,document,design}.py`, plus `__init__.py` files.
- Unused Node scaffold (`index.js`, `package.json`, `package-lock.json`) deleted; no `node_modules` was present. Root is Python-only now.
- All numerical work flows through `core/math_engine.py` (totals, averages, medians, percentages, safe formula evaluator) before file construction.
- All outputs pass through `core/validator.py` before download: existence check, minimum size, file-signature check; failures return a clean "validation failed" error rather than a broken download. Validator also cleans temp files.
- Files returned via FastAPI `FileResponse` for direct download.
- Spreadsheet engine emits real Excel formulas (`=SUM`, `=AVERAGE`), charts, multi-sheet workbooks, styled cells. Presentation engine: titled slides, bullets, speaker notes. Document engine: headings, paragraphs, formatted tables.
- Smoke-tested end to end after the layout change: all four engines produce valid files (verified by reopening with native libraries).

## Open questions & assumptions

- Assumed theme values are free-form strings applied generically; exact theme palette taxonomy not yet defined.
- Assumed JSON `data` shape is flexible per engine (charts, slides, report sections, chart specs); no formal per-engine schema documented beyond Pydantic contracts.
- No authentication on endpoints yet; unclear whether deployment targets require API keys or secured storage of credentials (any future secrets must live in secure storage, not in code or memory).
- Concurrent/long-running generation behavior and file retention policy (temp cleanup window) not yet specified.
- Whether frontend clients will consume this API, or if it stays a pure backend/dev tool.