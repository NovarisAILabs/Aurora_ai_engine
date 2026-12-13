# AURORA Creation Engine capability map

This map describes the current platform contract. Capability families are not all separate Python engines; several reuse the same specialist engine and shared runtime.

| Capability family | Current status | Existing implementation |
|---|---|---|
| Research and discovery | Partial | Multi-provider source discovery; requires Tavily, Brave Search or SerpAPI configuration; no automatic fact-checking |
| Software and development | Available | Code project packaging and smart-create |
| Data and mathematics | Available | Shared spreadsheet/design engines and safe math endpoints |
| Agents and automation | Partial | Tenant-scoped async jobs, bounded workflows and persistent approve/reject gates for creation tasks; no general autonomous agent or scheduler |
| Documents and knowledge | Available | DOCX/PDF generation and media embedding |
| Productivity and office | Available | Documents, spreadsheets, presentations, bounded workflows and async job execution |
| Design and creativity | Available | PNG banners, posters and charts |
| Image intelligence | Partial | Provider-backed generation and media-reference workflows |
| Video intelligence | Partial | Local motion/slideshow renderer; hosted AI video is provider-dependent |
| Audio and speech | Partial | Standalone MP3 speech synthesis and approval-gated audio transcription |
| Multimodal intelligence | Partial | Image/video upload and inspection paths |
| Communication and support | Partial | Retrieval-only answers from caller-supplied support knowledge; no persistent chatbot or ticketing connector |
| API and integration | Available | HTTP API, OpenAPI, tenant-key support, provider catalogue, Python/Node SDKs, stateless MCP JSON-RPC and tenant-scoped signed HTTPS webhook delivery with transactional job-state outbox, durable retries and manual retry controls |
| Education and learning | Partial | Lesson scaffolds and source-grounded practice prompts; no adaptive tutor or curriculum verification |
| Business and operations | Available | KPI change analysis from supplied figures, reports, charts and spreadsheets; no CRM/ERP connectors |
| Translation and language intelligence | Partial | Local plus provider-fallback language identification, provider-backed text/batch translation, and TXT/DOCX/PDF upload translation into DOCX/PDF; language coverage depends on provider/pair |

## 2.2 platform additions

The offline acceptance runner is exposed at `POST /api/v1/evaluations/run`; `GET /api/v1/platform/readiness` reports deployment topology and explicitly identifies multi-host queue and shared-artifact adapters as unavailable until implemented. The offline suite is a deterministic contract check, not a generative-model quality benchmark. The leased worker remains a single-host deployment unless a shared queue and object-storage adapters are added.

## Shared platform requirements

The shared foundation includes a central engine registry, specialist routing, provider failover, artifact verification, shared API-key and tenant identity handling, per-IP and per-tenant in-process rate limits, SQLite-backed async jobs, bounded multi-engine workflows, media references, research-provider adapters, request IDs, health/readiness checks and privacy-preserving aggregate metrics.

The next production layers are:

1. Tenant-scoped API credentials, quotas and usage accounting.
2. Durable asynchronous jobs with status polling, cancellation, startup recovery of queued work and a persistent webhook outbox.
3. Research adapters with source provenance, licensing checks and citation verification.
4. Agent/workflow runtime with explicit approval boundaries and resumable execution.
5. Python and Node SDKs, stateless MCP JSON-RPC and signed webhook adapters are available; multi-instance distributed workers and a dedicated broker remain future work.
6. Evaluation datasets and artifact-quality acceptance tests per capability family.

A capability must not move to `available` until its real execution path, authentication, limits, tests, monitoring and failure behavior are implemented.
