# AURORA Creation Engine 2.2 platform expansion

This release adds an offline acceptance harness and a machine-readable platform
readiness report. It does not silently promote partially implemented systems to
production-ready status.

## Seven workstreams

1. Distributed execution: the leased worker supports a single shared persistent
   filesystem. True multi-host execution is blocked because SQLite is not a
   distributed broker and local artifact paths are not shared object storage.
2. Recovery: lease renewal, fencing, expiry handling and transactional webhook
   events exist. Expired jobs fail rather than blindly replay because a provider
   may already have charged for work before a crash.
3. Agent runtime: tenants can propose, approve/reject and queue bounded creation
   tasks. A resumable general-purpose agent loop, durable step journal, external
   actions and persistent agent memory remain future work.
4. MCP: stateless JSON-RPC methods support initialize, ping, tools/list and
   tools/call. This release adds protocol contract tests. Full Streamable HTTP
   sessions, SSE and independent MCP-client interoperability remain unverified.
5. Integrations: signed HTTPS webhooks have durable delivery retries. OAuth
   connectors for calendars, CRMs, drives and mail require provider-specific
   authorisation and are not claimed as available.
6. Audio/multimodal: speech synthesis, approval-gated transcription and media
   inspection/generation exist. Broad multimodal reasoning remains partial.
7. Evaluation: the offline suite checks math, MCP JSON-RPC and capability
   catalogue contracts. These are software acceptance tests, not model-quality
   benchmarks. Provider quality tests require explicitly configured credentials.

## New endpoints

- GET /api/v1/platform/readiness reports topology and multi-host blockers.
- POST /api/v1/evaluations/run runs all offline checks or a named subset.

## Deployment truth

The API and external worker must share the same persistent filesystem,
AURORA_STATE_DIR, AURORA_OUTPUT_DIR and provider configuration. Set
AURORA_JOB_DISPATCH_MODE=external and start python worker.py. This is a
single-host/semi-separated deployment, not a horizontally distributed queue.
Setting database or bucket environment variables does not enable adapters.
