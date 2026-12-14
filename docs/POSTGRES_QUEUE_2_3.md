# Shared PostgreSQL and durable agent runtime (2.4)

This release adds an opt-in shared job runtime. SQLite remains the default. PostgreSQL is selected explicitly and requires a shared PostgreSQL database plus S3-compatible object storage (AWS S3, Cloudflare R2, or MinIO).

## Runtime components

- `core/postgres_jobs.py`: tenant-digested queue, advisory-lock admission, atomic `FOR UPDATE SKIP LOCKED` claims, worker lease tokens/fencing, heartbeat and terminal lease-expiry handling.
- `core/postgres_webhooks.py`: PostgreSQL subscription store and retryable delivery outbox. Job completion/failure/cancellation lifecycle events are inserted into the same PostgreSQL transaction as the job state change.
- `core/object_storage.py`: S3-compatible artifact upload/download/delete with tenant/job-scoped keys and prefix traversal guards.\n- `core/postgres_agents.py`: shared tenant-scoped agent approvals, task state, durable step journal, lifecycle event history, legacy approval migration, and queued-task cancellation. The first journaled execution step delegates to the existing creation job queue.
- `main.py` and `worker.py`: explicit backend selection; both API and standalone worker use the same selected store. Job download endpoints retrieve shared objects into temporary response files and clean them after sending.
- PostgreSQL integration tests exercise independent worker processes, lease fencing, tenant isolation, atomic webhook events, and object-storage handoff.

## Configuration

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
- In PostgreSQL mode, agent approval/task records and their execution-step journal are shared across API replicas. Legacy SQLite approvals are migrated once using the shared migration marker. SQLite mode remains unchanged.\n- The current durable agent executor journals one bounded `creation_job` handoff and derives its running/terminal state from the shared creation queue. It is not yet a general multi-step autonomous tool runner; arbitrary code execution and unapproved external side effects remain unsupported.
- A lease expiry is terminal; no automatic replay is attempted because provider work may already have incurred cost.
- No credentials, database, bucket, or production resources are provisioned by this code change. SQLite remains active until the operator explicitly selects PostgreSQL and supplies valid service configuration.
- The webhook dispatcher can run on multiple API replicas; row-level locking prevents two dispatchers from claiming the same due delivery concurrently.
