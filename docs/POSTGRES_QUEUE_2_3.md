# PostgreSQL queue adapter foundation (2.3)

`core/postgres_jobs.py` adds a PostgreSQL-backed leased queue implementation for deployments preparing to move beyond the single-host SQLite broker.

## Implemented queue primitives

- Tenant ownership is stored as SHA-256 digests, not bearer credentials.
- Per-tenant active-job admission is serialized with a transaction-scoped advisory lock.
- Workers claim work atomically with `FOR UPDATE SKIP LOCKED`, allowing concurrent worker processes to avoid duplicate claims.
- Every leased claim receives a fresh fencing token; heartbeat, completion and failure updates require the matching token.
- Lease expiry is terminal by default. The adapter does not automatically replay possibly billable provider work.
- Queue state, ownership, attempts, lease data and artifact metadata are stored in PostgreSQL.
- Expired rows are purged, with best-effort cleanup only for paths contained in the configured output directory.

## Important integration boundary

This is an adapter implementation, not yet the active production backend. The current FastAPI runtime still constructs the SQLite `JobStore`, and the webhook subscription/outbox implementation is still SQLite-backed. The adapter also stores local artifact paths; it does not make those files visible across hosts.

Do not set a database URL and assume horizontal deployment is enabled. Before activating this backend in production, the next integration change must:
1. wire an explicit backend selector into the API and worker entry points;
2. move webhook subscriptions and the transactional lifecycle outbox onto the same shared database (or implement a reliable bridge);
3. add S3-compatible artifact upload/download and switch download responses away from local `FileResponse`;
4. run PostgreSQL integration tests with two independent worker processes, including lease fencing, tenant isolation, concurrent claim contention, cancellation and expiry.

The adapter imports psycopg lazily. SQLite-only installations do not need to import this module. A PostgreSQL integration test requires a disposable PostgreSQL instance; no live database, paid service or credentials are provisioned by this change.