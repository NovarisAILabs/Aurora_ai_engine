# Shared PostgreSQL and multi-step agent runtime (2.5)

This release adds an opt-in shared job runtime. SQLite remains the default. PostgreSQL is selected explicitly and requires a shared PostgreSQL database plus S3-compatible object storage (AWS S3, Cloudflare R2, or MinIO).

## Runtime components

- `core/postgres_jobs.py`: tenant-digested queue, advisory-lock admission, atomic `FOR UPDATE SKIP LOCKED` claims, worker lease tokens/fencing, heartbeat and terminal lease-expiry handling.
- `core/postgres_webhooks.py`: PostgreSQL subscription store and retryable delivery outbox. Job completion/failure/cancellation lifecycle events are inserted into the same PostgreSQL transaction as the job state change.
- `core/object_storage.py`: S3-compatible artifact upload/download/delete with tenant/job-scoped keys and prefix traversal guards.
- `core/postgres_agents.py` and `core/postgres_agent_workflows.py`: shared tenant-scoped approvals, durable step journal, event history, per-step human checkpoints, lease claims/fencing, bounded output references, and safe cancellation.
- `core/agent_executor.py`: allowlisted multi-step executor for deterministic math, education, business-metrics and supplied-knowledge support tools. It resolves references to earlier step outputs and never runs arbitrary code.\n- `main.py` and `worker.py`: explicit backend selection; the standalone worker runs both the creation-job worker and the PostgreSQL agent-step worker. Job download endpoints retrieve shared objects into temporary response files and clean them after sending.
- PostgreSQL integration tests exercise independent worker processes, lease fencing, tenant isolation, atomic webhook events, and object-storage handoff.

## Multi-step agent worker settings\n\nThe standalone worker starts an agent-step worker automatically in PostgreSQL mode. Optional settings: `AURORA_AGENT_WORKER_CONCURRENCY` (default 2), `AURORA_AGENT_WORKER_LEASE_SECONDS` (default 120), and `AURORA_AGENT_WORKER_POLL_SECONDS` (default 1). Expired agent-step leases fail closed and are not automatically replayed, because a worker may have completed an operation before losing its lease.\n\n## Configuration

Keep the default SQLite mode unless you have provisioned and tested shared services.

```bash
AURORA_JOB_BACKEND=postgres
AURORA_SHARED_DATABASE_URL=postgresql://...
AURORA_OBJECT_STORAGE_BUCKET=your-bucket
AURORA_OBJECT_STORAGE_ENDPOINT=https://<account-or-endpoint>
AURORA_OBJECT_STORAGE_ACCESS_KEY_ID=...
AURORA_OBJECT_STORAGE_SECRET_ACCESS_KEY=...
AURORA_OBJECT_STORAGE_REGION=auto
AURORA_OBJECT_STORAGE_PREFIX=aurora-artifacts
AURORA_WEBHOOK_ALLOWED_HOSTS=hooks.example.com
AURORA_JOB_DISPATCH_MODE=external
```

Set the same database and object-storage configuration on every API and worker process. Keep credentials in the hosting platform's secret manager; never commit them.

## Existing SQLite data migration

If `AURORA_STATE_DIR/creation_jobs.sqlite3` exists, PostgreSQL startup refuses to silently ignore it. Review backups and provision PostgreSQL/object storage first, then set `AURORA_MIGRATE_SQLITE_STATE=true` for the migration startup. It copies tenant-scoped job records, uploads completed local artifacts to object storage, marks previously running jobs failed rather than replaying possibly billable work, and migrates webhook subscriptions/outbox rows. Remove the migration flag after a successful migration. Keep the original SQLite file as a backup until the migrated data has been verified.

The migration is idempotent for row IDs, but it is not a substitute for a tested backup/restore plan. Run it once under controlled maintenance and verify counts and sample downloads before routing traffic.

## Safety and remaining boundaries

- PostgreSQL queue and webhook state are shared across API/worker hosts; generated artifacts are stored in shared object storage.
- In PostgreSQL mode, agent approval/task records and their execution-step journal are shared across API replicas. Legacy SQLite approvals are migrated once using the shared migration marker. SQLite mode remains unchanged.
- Multi-step agent workflows are submitted at `POST /api/v1/agents/workflows`, initially paused for explicit task approval, then executed one allowlisted step at a time by the separate worker. Steps can reference earlier outputs with `{"$ref": 1}` or a bounded nested path such as `{"$ref": 1, "path": ["mean"]}`.\n- A step marked `requires_approval: true` pauses the workflow until the owner calls `POST /api/v1/agents/tasks/{task_id}/steps/{ordinal}/approve`; rejection stops the remaining workflow. `GET /api/v1/agents/tasks/{task_id}` returns step states, outputs and event history.\n- The current allowlist includes deterministic math, education lesson/quiz, caller-supplied business metrics and caller-supplied support knowledge. Research and translation provider calls, arbitrary code, external account actions, outbound side effects and paid inference are deliberately excluded.\n- Agent workflows require PostgreSQL mode and a running standalone worker configured with the same database. SQLite remains supported for the existing approval-gated artifact job flow, but does not run multi-step agent workflows.
- A lease expiry is terminal; no automatic replay is attempted because provider work may already have incurred cost.
- No credentials, database, bucket, or production resources are provisioned by this code change. SQLite remains active until the operator explicitly selects PostgreSQL and supplies valid service configuration.
- The webhook dispatcher can run on multiple API replicas; row-level locking prevents two dispatchers from claiming the same due delivery concurrently.


## Intelligent agent workflow planner (2.6.0)

`POST /api/v1/agents/plan-workflow` accepts a natural-language `goal` and optional caller-supplied `context`. It returns a deterministic local plan with action inputs, explanations, missing information, and explicit non-execution status. The MCP tool `aurora.agents.plan_workflow` exposes the same planning function.

The planner currently routes supported arithmetic requests to `aurora.math.evaluate` and optional `aurora.math.summarize` dependency chains; lesson and quiz requests to the education tools; support answers only when both a question and knowledge records are supplied; and business metrics only when metrics are supplied. All actions are checked against the same allowlist and payload validation used by the worker.

This is a deterministic rule-based first release, not an LLM planner. It makes no hosted inference calls, does not invent missing source data, and never submits or executes a workflow. A ready plan must still be reviewed and explicitly submitted through `POST /api/v1/agents/workflows`; that durable workflow then requires the existing approval and PostgreSQL/external-worker runtime. Unsupported or ambiguous goals return `needs_input` rather than claiming the task can be completed.
