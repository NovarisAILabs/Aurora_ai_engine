# AURORA Creation Engine API Quickstart

AURORA Creation Engine is an independently deployable HTTP service. Client applications do not need the AURORA Personal Intelligence app to use it.

## Base URL and API schema

- Production base URL: use the deployment URL supplied by your operator.
- OpenAPI schema: `GET /openapi.json`
- Interactive API reference: `GET /docs`
- Capability catalogue: `GET /api/v1/capabilities`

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
