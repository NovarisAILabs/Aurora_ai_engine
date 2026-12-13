# AURORA Creation Engine

A standalone modular Python FastAPI creation platform with seven specialist artifact engines, translation, speech, education, support, business analytics and agent-planning services, a shared validation/runtime layer, a public capability catalogue, safe math APIs, and a versioned HTTP interface for independent client applications.

## Architecture

```
main.py                  FastAPI entry point + Creation Orchestrator
schemas.py               Pydantic JSON contracts (requests, blueprints)
core/math_engine.py      Deterministic aggregation + safe formula evaluation
core/validator.py        File integrity checks, non-empty output checks, temp cleanup
engines/spreadsheet.py   openpyxl -> .xlsx (formulas, charts, styling)
engines/presentation.py  python-pptx -> .pptx (titles, bullets, speaker notes)
engines/document.py      python-docx -> .docx (headings, paragraphs, tables)
engines/design.py        Pillow -> .png (bar/line/pie charts, banners)
engines/image.py         Provider-backed AI image generation (fails honestly when providers are unavailable)
engines/video.py         narrated multi-scene .mp4 (images + edge-tts + moviepy)
engines/code_app.py      safe source validation + project ZIP packaging (no code execution)
core/engine_registry.py central specialist-engine catalogue and concurrency gates
core/jobs.py             SQLite job persistence, tenant ownership, retention and cancellation
core/agent_approvals.py  Persistent tenant-scoped approval queue for bounded agent tasks
core/provider_registry.py non-secret provider configuration and engine coverage
core/research_engine.py multi-provider source discovery and deduplication
core/runtime.py          safe output dir, slugs, rate limiter
```

Engines load independently: if one optional dependency is missing (e.g. moviepy), only that engine is disabled and `/health` reports it under `unavailable`.

Every request flows: Orchestrator -> engine -> math engine (numbers first) -> file build -> validator (signature, size, non-empty) -> downloadable `FileResponse`.

## Run locally

```bash
pip install -r requirements.txt
uvicorn main:app --reload
```

Open the interactive API docs at http://localhost:8000/docs — paste any payload below into `POST /api/v1/create`.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness status + loaded engines |
| GET | `/readyz` | Strict readiness gate; returns HTTP 503 if any required engine failed to load |
| GET | `/api/v1/capabilities` | Live status catalogue for all 16 capability families |
| GET | `/api/v1/platform/readiness` | Proven platform readiness and multi-host blockers |
| POST | `/api/v1/evaluations/run` | Run deterministic offline acceptance checks |
| GET | `/api/v1/engines` | Live status and contract for the seven specialist engines |
| GET | `/api/v1/providers` | Non-secret provider configuration and engine coverage |
| POST | `/api/v1/jobs` | Queue an asynchronous artifact or workflow |
| GET | `/api/v1/jobs/{job_id}` | Read tenant-scoped job status |
| GET | `/api/v1/jobs/{job_id}/download` | Download a completed job artifact |
| DELETE | `/api/v1/jobs/{job_id}` | Cancel a queued job |
| GET | `/api/v1/usage` | Read tenant usage totals |
| POST | `/api/v1/research/search` | Search configured research providers with source provenance |
| POST | `/api/v1/research/pack` | Generate a research brief, source workbook and slide deck bundle |
| POST | `/api/v1/translate` | Translate text with automatic source-language detection |
| POST | `/api/v1/translate/batch` | Translate up to 50 text segments |
| POST | `/api/v1/translate/document` | Translate text and create a DOCX or PDF artifact |
| POST | `/api/v1/translate/detect` | Identify the likely language of text |
| GET | `/api/v1/translate/languages` | List languages supported by configured providers |
| POST | `/api/v1/audio/speech` | Generate a standalone MP3 speech file |
| POST | `/api/v1/audio/transcribe` | Transcribe a stored audio reference with explicit approval |
| POST | `/api/v1/education/lesson` | Build a structured lesson scaffold |
| POST | `/api/v1/education/quiz` | Build source-grounded practice questions |
| POST | `/api/v1/support/answer` | Retrieve relevant passages from supplied support knowledge |
| POST | `/api/v1/business/metrics` | Analyse KPI changes from supplied figures |
| POST | `/api/v1/agents/plan` | Create a bounded internal task plan |
| POST | `/api/v1/agents/tasks` | Propose a bounded creation task; does not execute before approval |
| GET | `/api/v1/agents/tasks/{approval_id}` | Read tenant-scoped approval state |
| POST | `/api/v1/agents/tasks/{approval_id}/approve` | Approve and queue the proposed task |
| POST | `/api/v1/agents/tasks/{approval_id}/reject` | Reject a pending task proposal |
| GET | `/api/v1/providers` | Non-secret provider configuration and engine coverage |
| POST | `/api/v1/jobs` | Queue an asynchronous artifact or multi-engine workflow |
| GET | `/api/v1/jobs/{job_id}` | Read tenant-scoped job status |
| GET | `/api/v1/jobs/{job_id}/download` | Download a completed job artifact |
| DELETE | `/api/v1/jobs/{job_id}` | Cancel a queued job |
| GET | `/api/v1/usage` | Read tenant job and artifact usage |
| POST | `/api/v1/research/search` | Search configured research providers with source provenance |
| POST | `/api/v1/math/summarize` | Bounded descriptive statistics for numeric values |
| POST | `/api/v1/math/evaluate` | Safe arithmetic expression evaluation (no code execution) |
| POST | `/api/v1/smart-create` | Turn a natural-language prompt into a generated artifact |
| POST | `/api/v1/create` | Create a single file and return it as a download |
| POST | `/api/v1/workflow-create` | Build up to six artifacts sequentially and download one ZIP bundle |

## Independent API clients

See [API Quickstart](docs/API_QUICKSTART.md) for authentication, asynchronous jobs, research, usage, SDKs, request examples and error handling. See [Capability Map](docs/CAPABILITY_MAP.md) for the honest status of all 16 platform capability families.

## Studio behaviour

Natural-language prompts in the studio use `/api/v1/smart-create` and the multi-provider planner. Pasting a JSON payload continues to use `/api/v1/create` for deterministic/manual builds. The Code / App engine packages validated source files and generated image assets into a ZIP; generated code is **not executed** by this service. Hosted planning is attempted first; deterministic local-router output is explicitly identified as a fallback and is not represented as generative AI. Image generation fails clearly if every configured image provider is unavailable; it does not return a decorative placeholder as the requested image. Run projects only in a separately isolated environment after review.

### Shared visual assets

All artifact engines can now include generated visuals where supported:
- Documents: add an `image` or `image_prompt` field, or an `images` list, to a section; optional per-image `caption` works in both DOCX and PDF exports.
- Presentations: add an `image` or `image_prompt` field to a slide; optional `caption`.
- Spreadsheets: add an `images` list with `prompt` and a worksheet `cell` (for example `D2`).
- Graphic design: add `image_prompt` (or `background_image`) to create a generated image background; `kind` accepts `poster` and `cover`.
- Code/App projects: add an `images` list with `prompt` and an optional safe ZIP `path` such as `assets/hero.png`.
- Videos: the existing scene engine uses the improved image engine for each scene.

Embedded image specs accept a prompt string or an object with `prompt`, optional `caption`, `style`, `negative_prompt`, and `seed`. Each artifact is limited to eight generated embedded images.

## Sample payloads

### 1. Spreadsheet (.xlsx)

```json
{
  "engine_type": "spreadsheet",
  "title": "Q3 Regional Sales",
  "data": {
    "rows": [
      {"category": "North", "value": 12500},
      {"category": "South", "value": 9800},
      {"category": "East", "value": 14300},
      {"category": "West", "value": 8700}
    ],
    "category_key": "category",
    "value_key": "value",
    "chart": {"type": "bar", "title": "Sales by Region", "labels": ["North", "South", "East", "West"], "series": [12500, 9800, 14300, 8700]},
    "formulas": {"Growth Margin": "(14300 - 8700) / 14300 * 100", "Target Delta": "9800 + 12500"}
  },
  "theme": {"primary": "1F4E79", "accent": "DDEBF7", "font": "Calibri"}
}
```

### 2. Presentation (.pptx)

```json
{
  "engine_type": "presentation",
  "title": "Aurora Product Launch",
  "data": {
    "subtitle": "Prepared by the Strategy Team",
    "slides": [
      {
        "title": "Market Overview",
        "bullets": ["Market grew 18% year over year", "Two direct competitors exited", "Customer demand shifting to cloud"],
        "notes": "Open with the growth stat; mention competitor exits only if asked."
      },
      {
        "title": "Launch Plan",
        "bullets": ["Beta in March", "Pricing review in April", "General availability in May"],
        "notes": "Emphasize the beta signup deadline."
      }
    ],
    "stats_rows": [
      {"value": 120}, {"value": 340}, {"value": 280}, {"value": 410}
    ],
    "value_key": "value"
  },
  "theme": {"primary": "1F4E79", "accent": "2E9BD6", "font": "Calibri"}
}
```

### 3. Document (.docx)

```json
{
  "engine_type": "document",
  "title": "Annual Operations Report",
  "data": {
    "subtitle": "Fiscal Year Summary",
    "sections": [
      {
        "heading": "Executive Summary",
        "paragraphs": ["Operations met all core SLA targets.", "Cost per unit fell for the third year running."],
        "bullets": ["Uptime 99.95%", "Ticket backlog down 22%"]
      },
      {
        "heading": "Risks",
        "paragraphs": ["Vendor concentration remains the top supply-chain risk."]
      }
    ],
    "table": {
      "title": "Regional Costs",
      "columns": ["region", "value"],
      "rows": [
        {"region": "North", "value": 45000},
        {"region": "South", "value": 38000},
        {"region": "East", "value": 51000}
      ]
    },
    "value_key": "value"
  },
  "theme": {"primary": "1F4E79"}
}
```

### 4. Design (.png)

Bar chart from rows:

```json
{
  "engine_type": "design",
  "title": "Monthly Signups",
  "data": {
    "kind": "chart",
    "rows": [
      {"category": "Jan", "value": 120},
      {"category": "Feb", "value": 180},
      {"category": "Mar", "value": 240},
      {"category": "Apr", "value": 210}
    ],
    "category_key": "category",
    "value_key": "value"
  },
  "theme": {"primary": "#1F4E79", "accent": "#2E9BD6", "background": "#FFFFFF", "text": "#404040", "width": 1200, "height": 675}
}
```

Pie chart variant — set `"kind": "pie"` and supply explicit labels/values:

```json
{
  "engine_type": "design",
  "title": "Traffic Sources",
  "data": {
    "kind": "pie",
    "labels": ["Search", "Social", "Email", "Direct"],
    "values": [48, 27, 15, 10]
  },
  "theme": {"primary": "#1F4E79", "accent": "#2E9BD6", "width": 1000, "height": 700}
}
```

Banner variant — set `"kind": "banner"` and add `"message": "Welcome to Aurora"` in `data`.

## Deployment notes

- **Docker / Hugging Face Spaces:** `Dockerfile` is Space-ready (port respects `$PORT`, defaults to 7860). Build with `docker build -t aurora . && docker run -p 7860:7860 aurora`.
- Generated files are staged in `AURORA_OUTPUT_DIR` (falls back to the system temp dir if that folder isn't writable) and deleted right after download.
- The container runs as uid 1000, matching Hugging Face Spaces.

### Configuration (environment variables / Space secrets)

| Variable | Purpose |
| --- | --- |
| `HF_TOKEN2` | Preferred dedicated Hugging Face Inference Providers token for routed image/video generation; fine-grained token with `Make calls to Inference Providers` permission |
| `HF_TOKEN` | Backwards-compatible fallback for routed image/video generation and existing Hub access; legacy Hub inference continues to use this variable |
| `FAL_API_KEY` or `FAL_KEY` | Authenticates optional fal hosted GPU inference; usage is metered and may be billable |
| `AURORA_ALLOW_PAID_INFERENCE` | Must be `true` to enable any metered hosted inference; defaults to `false` |
| `allow_paid_inference` | Explicit per-request boolean on `/api/v1/create` and `/api/v1/smart-create`; defaults to `false` and must be true alongside the server setting |
| `AURORA_FAL_IMAGE_MODEL` | fal image endpoint; default `fal-ai/flux-1/schnell` |
| `AURORA_FAL_VIDEO_MODEL` | fal video endpoint; default `fal-ai/wan/v2.7/text-to-video` |
| `AURORA_FAL_IMAGE_TIMEOUT` | Maximum image queue wait/inference time in seconds (default 240) |
| `AURORA_FAL_VIDEO_TIMEOUT` | Maximum video queue wait/inference time in seconds (default 600) |
| `AURORA_IMAGE_PROVIDERS` | Provider order, default `fal,huggingface_providers,diffusers,pollinations_v2,huggingface,pollinations` (metered providers are skipped unless server and per-request approval are enabled) |
| `POLLINATIONS_API_KEY` | Enables current Pollinations image API and optional hosted video generation; usage may be billable |
| `AURORA_POLLINATIONS_IMAGE_MODEL` | Image model ID; default `black-forest-labs/flux.1-schnell` |
| `AURORA_IMAGE_QUALITY` | Pollinations image quality hint; default `high` |
| `AURORA_LOCAL_IMAGE_MODEL` | Optional local Diffusers image model ID, e.g. `black-forest-labs/FLUX.1-schnell` |
| `AURORA_VIDEO_PROVIDER` | Legacy single-provider override: `local`, `wan_diffusers`, `pollinations`, `fal`, or `huggingface_providers` |
| `AURORA_VIDEO_PROVIDERS` | Ordered provider chain; default `huggingface_zerogpu,fal,huggingface_providers,pollinations,local` |
| `AURORA_HF_ZEROGPU_ENABLED` | Enables the LTX-2.3 ZeroGPU Gradio provider; defaults to `false` |
| `AURORA_HF_ZEROGPU_SPACE` / `AURORA_HF_ZEROGPU_API` | Space and Gradio endpoint; defaults to `Lightricks/LTX-2-3` and `/generate_video` |
| `require_ai_video` | Set `true` in video creation data to require LTX-2.3; errors are returned instead of silently falling back |
| `AURORA_HF_IMAGE_MODEL` / `AURORA_HF_VIDEO_MODEL` | Hugging Face Inference Providers model IDs |
| `AURORA_HF_IMAGE_PROVIDER` / `AURORA_HF_VIDEO_PROVIDER` | Provider route (`auto` by default; may be set to a supported provider) |
| `AURORA_HF_IMAGE_TIMEOUT` / `AURORA_HF_VIDEO_TIMEOUT` | Hugging Face client timeout in seconds |
| `AURORA_WAN_MODEL` | Wan Diffusers model ID; default `Wan-AI/Wan2.1-T2V-1.3B-Diffusers` |
| `AURORA_POLLINATIONS_VIDEO_MODEL` | Hosted video model ID; default `alibaba/wan-2.6` |
| `AURORA_API_KEY` | If set, both creation endpoints require an `X-API-Key` header |
| `AURORA_RATE_LIMIT` | Requests per minute per IP (default 20, `0` disables) |
| `AURORA_CORS_ORIGINS` | Comma separated allowed origins (default `*`) |
| `AURORA_RETENTION_MINUTES` | Stale staged files are purged at startup (default 60) |
| `LOG_LEVEL` | Default `INFO` |

If the image engine returns a placeholder labelled "AURORA VISUAL - PLACEHOLDER", no image provider responded. The response header `X-Aurora-Provider` tells you which one produced each image.

### Separate hosted GPU inference

AURORA can keep its API and artifact-building engines on a lightweight host while sending image/video jobs to fal's asynchronous GPU queue. Configure `FAL_API_KEY` (or `FAL_KEY`) and the model IDs above. Image generation defaults to `fal-ai/flux-1/schnell` (the `fal-ai/flux/schnell` alias is also available); video uses `fal-ai/wan/v2.7/text-to-video` by default (override with `AURORA_FAL_VIDEO_MODEL`) and sends prompt, duration, aspect ratio, resolution and safety settings. Hosted inference requires both `AURORA_ALLOW_PAID_INFERENCE=true` and request field `allow_paid_inference: true`; it is opt-in, metered, and may incur charges; AURORA does not claim it is a free unlimited GPU host. Queue timeouts, URL-host validation, output MIME checks, and output-size limits are enforced. The queue adapter automatically switches from `queue.fal.run` to fal's documented `queue.falrun.com` backup (and rewrites returned status/result URLs) only when the gateway connection cannot be established; it does not replay requests after HTTP errors or read timeouts. If remote video inference is unavailable, the existing local narrated-scene renderer remains the fallback.

For a fully self-hosted GPU service, deploy the same open model weights behind a private HTTP inference endpoint on a GPU-capable host and add a dedicated adapter; the AURORA main API should not be expected to execute large diffusion models on a CPU-only app host.

### Open model repositories and compute notes

See [models/README.md](models/README.md) for the open-weight image and video model integrations. Open model weights may be free to download under their stated licenses, but running them still requires suitable GPU compute. The local Diffusers and Wan backends are optional and are not installed by the default lightweight requirements. Pollinations and hosted inference services may charge for generation; configure them only after reviewing their current terms and pricing.

### Tests

```bash
pip install -r requirements-dev.txt
pytest
```
- Formula evaluation accepts arithmetic expressions only (numbers, `+ - * / % ** //`, parentheses) via an AST whitelist — no code execution.


## Multi-artifact creation workflow

Use `POST /api/v1/workflow-create` when one request should produce several deliverables together. The workflow accepts 1–6 tasks, runs them sequentially through the same specialist engines and validation boundary as normal creation, then returns a ZIP containing every artifact plus `manifest.json`. If any task fails, AURORA returns an error and removes staged partial outputs rather than returning an incomplete bundle.

Example:

```json
{
  "title": "Launch pack",
  "tasks": [
    {
      "engine_type": "document",
      "title": "Launch brief",
      "data": {
        "sections": [
          {"heading": "Overview", "paragraphs": ["A concise launch brief."]}
        ]
      }
    },
    {
      "engine_type": "presentation",
      "title": "Launch slides",
      "data": {
        "slides": [
          {"title": "Launch", "bullets": ["Goal", "Audience", "Next steps"]}
        ]
      }
    },
    {
      "engine_type": "design",
      "title": "Launch banner",
      "data": {"kind": "banner", "message": "A new chapter begins"}
    }
  ]
}
```

Each task may set `allow_paid_inference` to `true` only when that specific request is approved; the server must also have paid inference enabled. It defaults to `false`. Code/App outputs remain ZIP source packages and are never executed by the workflow. The six-task limit and sequential execution keep memory and CPU use bounded on small hosting plans.


### Advanced media composition

- **Documents:** each section accepts an `images` array (up to the shared eight-image artifact limit); every image can include its own caption, style, seed, and negative prompt. The original single `image` / `image_prompt` fields remain supported.
- **Presentations:** each slide accepts up to four `images`, arranged in a bounded visual grid with optional per-image captions. Existing single-image slides remain compatible.
- **Videos:** local scene rendering accepts optional `overlay_text`, `caption`, or `title` per scene, a bounded per-scene `duration` (2–30 seconds), and a global `transition` value of `fade` or `none`. Captions are rendered locally with Pillow; scene fades work in the CPU fallback and do not require a paid provider.
- All generated intermediate media is staged in temporary files and cleaned up after the artifact is rendered. Hosted GPU inference remains opt-in and is never silently enabled by these features.

Example video scene:

```json
{
  "engine_type": "video",
  "title": "A short explainer",
  "data": {
    "transition": "fade",
    "scenes": [
      {
        "prompt": "A clean illustration of the water cycle",
        "narration": "Water moves through evaporation, condensation, and precipitation.",
        "overlay_text": "The Water Cycle",
        "duration": 6
      }
    ]
  }
}
```


## Media understanding and reusable references

AURORA exposes a separate media-reference pipeline for uploads that need to be reused across multiple creation steps:

| Endpoint | Purpose |
| --- | --- |
| `POST /api/v1/media/upload` | Upload an image, audio, or video (20 MB maximum) and receive an opaque `media_ref`. |
| `POST /api/v1/media/inspect` | Inspect image dimensions/format/approximate color or audio/video technical metadata. Optional image captioning requires explicit paid-inference approval. |
| `POST /api/v1/media/image-to-image` | Transform a referenced image using the configured Hugging Face image-to-image model. Both request-level and server-level paid-inference approval are mandatory. |
| `POST /api/v1/media/image-to-video` | Create a local motion-clip from a referenced image, with a prompt lower-third. This is a lightweight Ken Burns-style motion render, not generative video synthesis. |

References are UUIDs, not file paths or URLs. They expire after six hours, are limited to uploads of 20 MB, and are stored under the service's temporary media directory. The store prunes expired references during uploads, writes payloads and metadata atomically, and caps active references at 500 by default (`AURORA_MAX_MEDIA_REFERENCES` can lower or raise that bound). The service never fetches arbitrary user-supplied media URLs. Image inspection without a vision model reports technical properties only. With both approval gates enabled, image captioning uses the configured Hugging Face vision model; audio can be transcribed with the configured speech model; and video can be sampled at up to three key frames for visual descriptions. Audio/video metadata is reported through ffprobe when available. These hosted semantic operations are optional, bounded, and may incur provider usage charges; they are never silently enabled.

For image captioning and sampled video key-frame descriptions, configure `HF_TOKEN2` (or `HF_TOKEN`) and optionally `AURORA_HF_VISION_MODEL` / `AURORA_HF_VISION_PROVIDER`. Audio transcription uses `AURORA_HF_ASR_MODEL` (default `openai/whisper-large-v3-turbo`). Image-to-image uses `AURORA_HF_IMAGE_TO_IMAGE_MODEL` (default `timbrooks/instruct-pix2pix`). These hosted inference paths remain disabled unless `AURORA_ALLOW_PAID_INFERENCE=true` and the request explicitly sets `allow_paid_inference=true`.



## Production observability and scheduled monitoring

- `GET /ops/metrics` returns process uptime, in-flight requests, total requests, server-error totals, per-route status counts, and bounded p50/p95/max latency samples. It stores only route templates and aggregate counters; it does not retain request bodies, query strings, client IP addresses, credentials, or generated content.
- The telemetry is process-local and resets when the service restarts. It is intended for lightweight operational visibility, not as a replacement for durable metrics storage or distributed tracing.
- GitHub Actions workflow **AURORA Production Monitor** checks `/health`, `/readyz`, `/ops/metrics`, and the seven-engine inventory every 30 minutes. It retries transient failures, writes a JSON report, and uploads that report as a short-lived workflow artifact. It performs read-only checks and never generates media or calls paid inference.
- Run the monitor manually from **Actions → AURORA Production Monitor → Run workflow** to check production on demand.


## Translation and language intelligence

Configure one or more provider integrations:
- `DEEPL_API_KEY` (optionally `DEEPL_API_BASE` for Free or Pro API hosts).
- `GOOGLE_TRANSLATE_API_KEY`.
- `LIBRETRANSLATE_URL` and optionally `LIBRETRANSLATE_API_KEY`.
- `AZURE_TRANSLATOR_KEY` and optionally `AZURE_TRANSLATOR_REGION` / `AZURE_TRANSLATOR_ENDPOINT`.

The API automatically detects source language locally when `source_language` is `auto`; if the input is too short for local detection, the selected provider can perform detection. Translation then tries configured providers in order: DeepL, Google Cloud Translation, LibreTranslate, and Azure Translator. Provider support differs by language and pair; `GET /api/v1/translate/languages` returns the union of catalogues that configured providers successfully expose. A configured provider may still reject a particular pair or quota. Text is sent only to providers explicitly configured by the operator.

```json
{
  "text": "Good morning, how are you?",
  "source_language": "auto",
  "target_language": "yo"
}
```

Batch translation accepts 1-50 segments at `POST /api/v1/translate/batch`; each segment is isolated, results remain in input order, and partial provider failures are reported per item instead of discarding successful translations. Upload `.txt`, `.docx` or text-based `.pdf` files to `POST /api/v1/translate/file` to receive a translated DOCX/PDF. Scanned PDFs need OCR first. `POST /api/v1/translate/detect` prefers configured Google/LibreTranslate detection for broader coverage and falls back to local language detection when those providers are unavailable.

## Additional capability services

- Audio speech synthesis uses the existing Edge TTS dependency. Audio transcription reuses the uploaded-media workflow and requires both request-level and server-level hosted-inference approval.
- Education endpoints generate lesson scaffolds and source-grounded practice prompts; they do not claim to independently verify curriculum facts.
- Support answers retrieve passages from a caller-supplied knowledge set and refuse to invent an answer when no relevant passage is found.
- Business KPI analysis uses only caller-supplied values. It does not fetch or fabricate company metrics.
- Agent planning validates a bounded allowlist of internal actions. It does not execute arbitrary code or external account side effects.

## MCP tool server (1.8.0)

AURORA exposes a stateless, authenticated MCP-compatible JSON-RPC endpoint at `POST /mcp`, with discovery metadata at `GET /.well-known/mcp.json`. It supports `initialize`, `ping`, `tools/list`, and `tools/call` for bounded existing capabilities: capability discovery, provider-backed research, language detection and translation, safe math, lesson/quiz generation, knowledge-grounded support, business metric analysis, and bounded agent planning.

Send `X-API-Key` when API authentication is configured. No arbitrary shell, filesystem, account access, external side effects, or unapproved paid-inference tools are exposed. This stateless JSON-RPC surface is intended for MCP clients using the supported HTTP transport; it does not provide outbound webhooks or a persistent MCP session store.

Example initialization:

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"aurora-client","version":"1.0"}}}
```

Example tool discovery:

```json
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
```

Example safe math tool call:

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"aurora.math.evaluate","arguments":{"expression":"(12 + 8) / 4"}}}
```


## Approval-controlled agent tasks (1.9.0)

Agent task proposals are persisted in a separate SQLite store and scoped to the authenticated tenant. Creating a proposal never starts a worker. A caller must review the goal and request, then explicitly call the approve endpoint; rejection is also explicit. Approval submits only the existing bounded artifact/workflow job format to the established queue. Arbitrary code execution, external account actions, and paid inference are not enabled by this workflow. Approval records expire according to `AURORA_AGENT_APPROVAL_RETENTION_HOURS` (default 24). This is an approval gate for creation jobs, not a general autonomous agent runtime or distributed worker system.


## Signed webhooks and durable delivery (2.0.1)

Configure `AURORA_WEBHOOK_ALLOWED_HOSTS` as a comma-separated list of exact DNS hostnames controlled or approved by the operator (for example, `hooks.example.com`). Only HTTPS on port 443 is accepted; IP-literal hosts, embedded credentials, query strings, fragments, unlisted hosts and redirects are rejected. This allowlist is the SSRF boundary: do not allowlist internal infrastructure or hosts you do not trust.

Authenticated tenants can register up to 10 subscriptions with `POST /api/v1/webhooks`, list them with `GET /api/v1/webhooks`, and disable one with `DELETE /api/v1/webhooks/{subscription_id}`. Recent delivery attempts are visible at `GET /api/v1/webhooks/deliveries`; terminal failures can be manually requeued with `POST /api/v1/webhooks/deliveries/{delivery_id}/retry`. The create response contains a randomly generated signing secret exactly once; store it securely. Requests include `X-Aurora-Event`, `X-Aurora-Delivery`, `X-Aurora-Timestamp` and `X-Aurora-Signature`. The signature is HMAC-SHA256 over `timestamp + "." + raw_body`; verify it with constant-time comparison and reject stale timestamps. Events: `job.completed`, `job.failed`, `job.cancelled`.

The webhook subscription store shares the same SQLite database file as creation jobs. On upgrade from 2.0.0, existing subscriptions and delivery records are copied idempotently from the previous `webhooks.sqlite3` file into the shared job database; the old file is retained as a backup. Job completion, failure, cancellation and restart-failure transitions insert webhook outbox records in the same SQLite transaction as the job-state update, preventing the notification gap between state changes and event enqueue. The outbox deduplicates each subscription/event pair, retries transient failures with bounded exponential backoff (up to 8 attempts), and marks exhausted deliveries dead. Dead deliveries can be manually requeued by their owning tenant. Redirects are not followed. A small in-process dispatcher claims outbox rows atomically and is stopped cleanly during application shutdown. This is durable retrying delivery, not a horizontally scalable message broker; multi-instance deployments should use a shared durable database and dedicated worker service.


## Durable worker process (2.1.0)

The asynchronous creation queue supports a separate worker process. The API and worker must share the same local persistent filesystem, including AURORA_STATE_DIR (SQLite database) and AURORA_OUTPUT_DIR (generated artifacts). SQLite is deliberately used without an external broker; do not put this database on an arbitrary network filesystem or treat this as a multi-host distributed queue.

For a split API/worker deployment, set AURORA_JOB_DISPATCH_MODE=external on the API service and run python worker.py in a worker process with the same state/output directories and provider configuration. For the existing single-service deployment, leave the default inline mode unchanged. Configure AURORA_JOB_WORKERS for inline execution or AURORA_JOB_WORKER_CONCURRENCY for the worker process, and AURORA_JOB_WORKER_LEASE_SECONDS (minimum 30 seconds, default 180).

Workers claim queued jobs atomically, renew time-limited leases while running, and commit results only while holding the matching lease token. A crashed worker's expired job is marked failed and emits the normal transactional webhook event. It is not automatically re-run: provider calls may have incurred costs before a crash, so automatic retries could duplicate paid work. Submit a new job after reviewing the failure. /health and /readyz expose dispatch mode and non-sensitive queue counts.


## Platform readiness and evaluations

See [Platform Expansion 2.2](docs/PLATFORM_EXPANSION_2_2.md) for the seven workstreams, verified capabilities, deployment limitations and the offline acceptance suite.
