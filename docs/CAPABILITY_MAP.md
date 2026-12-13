# AURORA Creation Engine capability map

This map describes the current platform contract. Capability families are not all separate Python engines; several reuse the same specialist engine and shared runtime.

| Capability family | Current status | Existing implementation |
|---|---|---|
| Research and discovery | Planned | No production web-search/source-verification adapter exposed |
| Software and development | Available | Code project packaging and smart-create |
| Data and mathematics | Partial | Spreadsheet/design plus safe math endpoints |
| Agents and automation | Planned | No durable agent scheduler, approvals or webhook runner |
| Documents and knowledge | Available | DOCX/PDF generation and media embedding |
| Productivity and office | Partial | Documents, spreadsheets, presentations, bounded workflows |
| Design and creativity | Available | PNG banners, posters and charts |
| Image intelligence | Partial | Provider-backed generation and media-reference workflows |
| Video intelligence | Partial | Local motion/slideshow renderer; hosted AI video is provider-dependent |
| Audio and speech | Partial | Narration in supported video workflows; no standalone audio API |
| Multimodal intelligence | Partial | Image/video upload and inspection paths |
| Communication and support | Planned | No production support-agent runtime |
| API and integration | Available | Versioned HTTP API and OpenAPI; SDK, MCP and webhooks remain future work |
| Education and learning | Partial | Educational content artifacts; no adaptive tutor |
| Business and operations | Partial | Reports, charts and spreadsheets; no CRM/ERP connectors |

## Shared platform requirements

The current shared foundation includes request validation, specialist-engine routing, provider failover, artifact verification, API-key gating, per-IP rate limiting, bounded workflows, media references, request IDs, health/readiness checks and privacy-preserving aggregate metrics.

The next production layers are:

1. Tenant-scoped API credentials, quotas and usage accounting.
2. Durable asynchronous jobs with status polling, cancellation and webhooks.
3. Research adapters with source provenance, licensing checks and citation verification.
4. Agent/workflow runtime with explicit approval boundaries and resumable execution.
5. SDKs and integration adapters, including MCP.
6. Evaluation datasets and artifact-quality acceptance tests per capability family.

A capability must not move to `available` until its real execution path, authentication, limits, tests, monitoring and failure behavior are implemented.
