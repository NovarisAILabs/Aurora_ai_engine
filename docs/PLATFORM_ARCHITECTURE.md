# AURORA Creation Engine — shared platform architecture

AURORA Creation Engine is a standalone creation and workflow service. AURORA Personal Intelligence is one possible API client, not a required runtime dependency.

## Request lifecycle

```text
Client
  -> API authentication and rate limiting
  -> request/schema validation
  -> engine registry and task router
  -> planner/provider adapter (or explicitly-labelled local fallback)
  -> specialist engine
  -> artifact integrity verification
  -> direct response OR asynchronous job store
  -> tenant-scoped status and download
```

## Specialist engine registry

One registry owns the seven installed engines, their import status, output type, descriptive contract and concurrency limit. API routes and job workers use the same engine instances and semaphore gates. An unavailable optional engine is reported instead of silently substituted.

- Spreadsheet: workbook, formulas, charts and formatting.
- Presentation: PPTX with speaker notes, images and native slide transitions.
- Document: DOCX and PDF reports.
- Design: PNG layouts, banners, posters and charts.
- Image: multi-provider image creation; provider exhaustion is an explicit error.
- Video: narrated multi-scene rendering plus configured AI-video adapters; local slideshow output remains labelled as local.
- Code: validated project source ZIP; generated source is not executed.

## Shared provider registry

The provider catalogue reports provider IDs, categories, configured status and supported engine families. It never returns secret values. Actual reachability is checked during a generation/search call, not inferred solely from the presence of a key. Paid inference requires both server-side enablement and request-level approval.

## Asynchronous job runtime

`POST /api/v1/jobs` accepts a single smart/structured artifact task or a bounded multi-engine workflow. The SQLite store persists:
- tenant digest and job state;
- request payload and timestamps;
- generated artifact path and safe metadata;
- expiry and failure reason.

Job status, cancellation and download endpoints enforce tenant ownership. Queued work can resume after restart; an interrupted running job is marked failed rather than falsely reported as completed. Artifacts are retained for the configured period (24 hours by default).

The built-in ThreadPoolExecutor and SQLite store are single-process infrastructure. For multiple service replicas, configure a shared persistent filesystem and move queue coordination, rate limiting and usage accounting to a distributed service (for example, a managed queue and relational database). This implementation does not claim distributed exactly-once execution.

## Research source discovery

The research adapter can query Tavily, Brave Search and SerpAPI concurrently when their server-side keys are configured. It normalises source records, deduplicates canonical URLs and records which provider supplied each source. It does not crawl arbitrary URLs, invent citations or claim a search result has been independently fact-checked.

## Tenant access

- Legacy shared-key deployments continue to accept `AURORA_API_KEY`.
- Multiple client tenants can use `AURORA_TENANT_API_KEYS_JSON`, mapping tenant IDs to SHA-256 key hashes.
- Tenant job ownership uses a digest; raw API keys are not written into the job database.
- Per-IP and per-tenant sliding-window limits are process-local and should be backed by a distributed gateway in multi-replica deployments.

## Capability status policy

The 15-family catalogue is a product map, not 15 independent empty Python modules. It labels working services `available`, partial integrations `partial`, and missing production capabilities `planned`. A family must not be promoted to `available` until its real execution path, security boundary, provider failure behavior and acceptance tests exist.

## Next platform layers

1. Distributed queue, persistent relational storage and cross-replica usage accounting.
2. Webhook delivery with signatures, retries, endpoint validation and SSRF protections.
3. General agent runtime with scoped tools, human approvals and resumable state.
4. Citation verification and licensing/provenance evaluation for research results.
5. MCP server and additional SDKs/connectors.
6. Standalone audio/transcription and richer multimodal understanding.
7. Per-engine quality evaluations using real artifact inspection, not just file-exists tests.
