"""Honest platform readiness and deployment topology reporting."""
from __future__ import annotations
import os
from typing import Any

def platform_readiness(dispatch_mode: str, queue_snapshot: dict[str, Any], capability_count: int,
                       evaluation_available: bool = True) -> dict[str, Any]:
    shared_database=bool(os.getenv("AURORA_SHARED_DATABASE_URL","").strip())
    shared_artifacts=bool(os.getenv("AURORA_SHARED_ARTIFACT_STORE","").strip())
    # These variables are informational only: the current code has no adapters.
    distributed_adapter=False
    checks=[
      {"id":"single_host_worker","status":"available","detail":"Inline execution or leased external worker on one shared persistent filesystem."},
      {"id":"multi_host_queue","status":"unavailable","detail":"No shared PostgreSQL/Redis queue adapter; SQLite remains single-host."},
      {"id":"shared_artifact_storage","status":"unavailable","detail":"No S3-compatible artifact adapter; API and worker need the same persistent filesystem."},
      {"id":"agent_execution","status":"partial","detail":"Approval-gated bounded creation jobs exist; general resumable agent loops and external actions do not."},
      {"id":"mcp","status":"partial","detail":"Stateless JSON-RPC methods exist; full Streamable HTTP sessions/SSE are not verified."},
      {"id":"external_integrations","status":"partial","detail":"Signed HTTPS webhooks exist; OAuth calendar, CRM and drive connectors do not."},
      {"id":"audio_multimodal","status":"partial","detail":"Speech and media workflows exist; broad cross-modal reasoning is provider-dependent."},
      {"id":"offline_evaluations","status":"available" if evaluation_available else "unavailable","detail":"Deterministic local contract checks, not a generative-quality benchmark."},
    ]
    return {"service":"AURORA Creation Engine","dispatch_mode":dispatch_mode,"multi_host_ready":distributed_adapter and shared_database and shared_artifacts,
            "multi_host_blockers":["shared queue adapter","shared artifact storage adapter"],
            "shared_database_configured":shared_database,"shared_artifact_store_configured":shared_artifacts,
            "capability_families":int(capability_count),"queue":queue_snapshot,"checks":checks}
