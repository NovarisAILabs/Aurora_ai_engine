# AURORA Creation Engine API Quickstart

AURORA Creation Engine is an independently deployable HTTP service. Client applications do not need the AURORA Personal Intelligence app to use it.

## Base URL and API schema

- Production base URL: use the deployment URL supplied by your operator.
- OpenAPI schema: `GET /openapi.json`
- Interactive API reference: `GET /docs`
- Capability catalogue: `GET /api/v1/capabilities`
- Specialist engine catalogue: `GET /api/v1/engines`
- Provider catalogue: `GET /api/v1/providers`

Do not hard-code the current Render hostname into an SDK; make the base URL configurable.

## Authentication and limits

If the server has `AURORA_API_KEY` configured, send it as `X-API-Key` on protected endpoints. If the operator has not configured a key, the API is currently open subject to the configured rate limiter and CORS policy. Production operators should configure an API key, restrict CORS origins, and place the service behind an appropriate gateway before exposing it publicly.

The default rate limit is 20 requests per minute per client IP. Creation payloads are bounded; workflow creation accepts at most six tasks. Paid inference is disabled by default and must be explicitly enabled by both the request and server configuration.

## Create from a structured blueprint

```http
POST /api/v1/create
Content-Type: application/json
X-API-Key: YOUR_KEY
```

```json
{
  "engine_type": "document",
  "title": "Project brief",
  "data": {
    "format": "pdf",
    "subtitle": "A concise project brief",
    "sections": [
      {
        "heading": "Overview",
        "paragraphs": ["Describe the project and its purpose."],
        "bullets": ["Goal one", "Goal two"]
      }
    ]
  },
  "allow_paid_inference": false
}
```

The response is the generated file. Inspect `Content-Type`, `Content-Disposition`, `X-Aurora-Engine`, `X-Aurora-Provider`, `X-Aurora-Artifact-Status`, `X-Aurora-Duration-Ms`, and `X-Request-ID`. Store the response bytes as a file; do not assume every engine returns JSON.

## Create from natural language

```http
POST /api/v1/smart-create
Content-Type: application/json
```

```json
{
  "engine_type": "presentation",
  "prompt": "Create an eight-slide launch presentation with relevant images and fade transitions",
  "allow_paid_inference": false
}
```

Hosted planners are tried first. A deterministic local router is used for supported non-image requests when hosted planning is unavailable. A local-router result is a structured fallback, not proof that a generative model created the content. Image generation requires a working image provider and fails clearly if all providers are unavailable.

## Multi-artifact workflow

Use `POST /api/v1/workflow-create` to request a bounded bundle of up to six artifacts. The response is a ZIP containing the files and a manifest. A failed task prevents delivery of a partial bundle.

## Deterministic math

- `POST /api/v1/math/summarize` with `{"values":[2,4,6]}` returns count, sum, mean, min, max, median and population standard deviation.
- `POST /api/v1/math/evaluate` with `{"expression":"(12 + 8) / 4"}` safely evaluates a numeric arithmetic expression. It does not execute Python or arbitrary code.

## Media workflows

- `POST /api/v1/media/upload` stores a bounded upload and returns an opaque media reference.
- `POST /api/v1/media/inspect` returns supported technical metadata.
- `POST /api/v1/media/image-to-image` requires explicit request approval and server-side paid-inference approval.
- `POST /api/v1/media/image-to-video` creates a local motion clip from an image; it is not genuine text-to-video generation.

## Operational endpoints

- `GET /health`: liveness and provider configuration booleans (never secret values).
- `GET /readyz`: strict readiness for required engines.
- `GET /ops/metrics`: bounded aggregate process telemetry; no request bodies, prompts, credentials or client addresses are retained.

## Error handling

Treat non-2xx responses as failures. Common statuses include 401 for invalid API keys, 422 for invalid requests or unavailable image generation, 429 for rate limits, 503 for unavailable/busy engines or planners, and 500 for unexpected server errors. Use `X-Request-ID` to correlate a report with server logs.

## Capability status

The capability catalogue distinguishes `available`, `partial`, and `planned`. Do not assume a planned capability is callable just because it appears in the catalogue. The catalogue is the source of truth for this deployment's exposed feature families.


## Asynchronous creation jobs

Long-running work can be submitted without holding the HTTP connection open:

```http
POST /api/v1/jobs
Content-Type: application/json
X-API-Key: YOUR_KEY

{
  "job_type": "artifact",
  "mode": "smart",
  "engine_type": "presentation",
  "prompt": "Create a product launch deck with images and fade transitions"
}
```

The response returns a `job_id` and status/download URLs. Poll `GET /api/v1/jobs/{job_id}`; when the state is `completed`, download using `GET /api/v1/jobs/{job_id}/download`. Queued jobs can be cancelled using `DELETE /api/v1/jobs/{job_id}`; running work cannot be force-stopped. Jobs are isolated by tenant and retained for 24 hours by default. Configure `AURORA_STATE_DIR` on persistent storage when job state must survive container restarts. Running jobs interrupted by a restart are marked failed; jobs still queued are resumed on startup. The current executor and SQLite store are process-local and are not a distributed multi-replica queue.

A multi-engine job uses `job_type: "workflow"` and a `tasks` array with one to six standard workflow tasks.

## Tenant API keys

For multiple independent API clients, configure `AURORA_TENANT_API_KEYS_JSON` as a JSON object mapping tenant IDs to SHA-256 hashes of their API keys. The plaintext keys are distributed to clients separately and are never stored in this mapping. Example hash generation:

```python
import hashlib
print(hashlib.sha256(b"replace-with-a-long-random-api-key").hexdigest())
```

Example environment value:

```json
{"client-a":"<64-character-sha256-hex>","client-b":"<64-character-sha256-hex>"}
```

Set `AURORA_TENANT_RATE_LIMIT` to tune the per-tenant request limit. The existing per-IP limiter remains active as an additional guard. Both limiters are in-process, so production multi-replica deployments should put a shared gateway or distributed rate limiter in front of the service.

## Research source discovery

`POST /api/v1/research/search` accepts `{"query":"...","max_results":10}`. Configure one or more of `TAVILY_API_KEY`, `BRAVE_SEARCH_API_KEY`, or `SERPAPI_API_KEY`. Results include the provider name, source title, URL, snippet, publication metadata when supplied, and provider score. Duplicate URLs are merged across providers. A result is not automatically fact-checked; verify original sources before relying on claims. If no search provider is configured, the endpoint returns HTTP 503 rather than fabricating results.

## Client SDKs

- Python: `sdks/python/aurora_creation_engine`
- Node.js 18+: `sdks/javascript/index.js`

Both clients expose structured and smart creation, job submission/status/cancellation/download, capability/provider discovery, tenant usage, research and research-pack creation, translation (including file upload), education, support retrieval, business KPI analysis, bounded agent planning and speech synthesis. Keep the API base URL configurable.


## Translation and language detection

`POST /api/v1/translate` accepts `{"text":"Good morning","source_language":"auto","target_language":"fr"}`. The source language is detected locally, then the configured DeepL, Google Cloud Translation, LibreTranslate and Azure Translator providers are tried in order. `GET /api/v1/translate/languages` returns the union of supported target languages reported by the configured providers. Language coverage differs by provider and pair; this is not a promise that every language pair is supported.

`POST /api/v1/translate/detect` prefers configured Google Cloud Translation or LibreTranslate detection for wider coverage, then falls back to local language identification if provider detection is unavailable. Local detection works without a translation API key for supported language profiles. `POST /api/v1/translate/batch` accepts up to 50 text segments. `POST /api/v1/translate/document` turns supplied text into a DOCX or PDF file. `POST /api/v1/translate/file` extracts selectable text from TXT, DOCX or PDF uploads and generates a translated DOCX/PDF; scanned/image-only PDFs require OCR first. Both can optionally include the original text.

Configure `DEEPL_API_KEY`, `GOOGLE_TRANSLATE_API_KEY`, `LIBRETRANSLATE_URL` (and optional `LIBRETRANSLATE_API_KEY`), or `AZURE_TRANSLATOR_KEY` (optionally `AZURE_TRANSLATOR_REGION`). Text is sent only to providers the operator explicitly configures.

## Additional service endpoints

- `POST /api/v1/audio/speech`: standalone MP3 speech generation. The Python and Node SDKs expose `synthesize_speech` / `synthesizeSpeech`.
- `POST /api/v1/audio/transcribe`: transcribe an uploaded audio media reference; requires explicit request and server approval.
- `POST /api/v1/education/lesson` and `/api/v1/education/quiz`: lesson scaffolds and source-grounded practice prompts.
- `POST /api/v1/support/answer`: retrieve relevant passages from caller-supplied knowledge.
- `POST /api/v1/business/metrics`: calculate KPI changes from caller-supplied data.
- `POST /api/v1/agents/plan`: validate an allowlisted, approval-aware internal workflow plan; does not execute arbitrary actions.


## Platform readiness and offline evaluations

- GET /api/v1/platform/readiness reports the actual queue topology, artifact storage limitations, agent/MCP/integration status and offline evaluation availability. It will not report multi-host readiness merely because database or bucket environment variables are present; the corresponding adapters must exist.
- POST /api/v1/evaluations/run accepts an optional JSON checks array. With an empty object it runs the registered offline contract suite. These checks do not invoke paid providers or claim model-quality benchmarks.

Example:

    POST /api/v1/evaluations/run
    Content-Type: application/json
    {}

A passing response means the deterministic math, MCP JSON-RPC and capability-catalogue contracts passed in that process. It does not prove external MCP client compatibility, OAuth connector access, or multi-host deployment.
