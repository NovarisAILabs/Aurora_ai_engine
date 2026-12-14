"""PostgreSQL-backed leased queue primitives for horizontally shared workers.

This adapter deliberately keeps artifact paths as opaque metadata. A deployment
must pair it with shared artifact storage (or a shared mounted volume) before
placing API and worker processes on different hosts.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


class PostgresJobStore:
    """JobStore-compatible PostgreSQL queue with atomic SKIP LOCKED claims.

    psycopg 3 is imported lazily so SQLite-only installations remain lightweight.
    The schema is owned by this adapter and created idempotently on startup.
    """

    backend = "postgresql"

    def __init__(self, database_url: str, output_dir: str | Path,
                 retention_hours: int = 24, connect_timeout: int = 10, artifact_store=None) -> None:
        if not database_url or not database_url.strip():
            raise ValueError("AURORA_SHARED_DATABASE_URL is required for PostgreSQL jobs.")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("PostgreSQL jobs require psycopg[binary]>=3.2,<4.") from exc
        self._psycopg = psycopg
        self._dict_row = dict_row
        self.database_url = database_url
        self.output_dir = Path(output_dir).resolve()
        self.retention_seconds = max(1, int(retention_hours)) * 3600
        self.connect_timeout = max(2, min(30, int(connect_timeout)))
        self.artifact_store = artifact_store
        self._initialize()

    @staticmethod
    def _owner_digest(owner_id: str) -> str:
        return hashlib.sha256(str(owner_id).encode("utf-8")).hexdigest()

    def _connect(self):
        return self._psycopg.connect(
            self.database_url, connect_timeout=self.connect_timeout,
            row_factory=self._dict_row,
        )

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS aurora_creation_jobs (
                    job_id TEXT PRIMARY KEY,
                    owner_digest TEXT NOT NULL,
                    state TEXT NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
                    request_json JSONB NOT NULL,
                    title TEXT NOT NULL,
                    engine_type TEXT NOT NULL,
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL,
                    expires_at DOUBLE PRECISION NOT NULL,
                    result_path TEXT,
                    filename TEXT,
                    media_type TEXT,
                    size_bytes BIGINT,
                    provider TEXT,
                    artifact_status TEXT,
                    duration_ms INTEGER,
                    error TEXT,
                    lease_token TEXT,
                    lease_owner TEXT,
                    lease_expires_at DOUBLE PRECISION,
                    attempts INTEGER NOT NULL DEFAULT 0
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS aurora_jobs_claim_idx ON aurora_creation_jobs(state, created_at) WHERE state='queued'")
            db.execute("CREATE INDEX IF NOT EXISTS aurora_jobs_owner_idx ON aurora_creation_jobs(owner_digest, created_at DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS aurora_jobs_lease_idx ON aurora_creation_jobs(state, lease_expires_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS webhook_subscriptions(
                subscription_id TEXT PRIMARY KEY, owner_digest TEXT NOT NULL, target_url TEXT NOT NULL,
                signing_secret TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
                active BOOLEAN NOT NULL DEFAULT TRUE)""")
            db.execute("""CREATE TABLE IF NOT EXISTS webhook_outbox(
                delivery_id TEXT PRIMARY KEY, subscription_id TEXT NOT NULL REFERENCES webhook_subscriptions(subscription_id),
                event_key TEXT NOT NULL, event_type TEXT NOT NULL, payload_json JSONB NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at DOUBLE PRECISION NOT NULL, created_at DOUBLE PRECISION NOT NULL,
                updated_at DOUBLE PRECISION NOT NULL, last_status INTEGER, last_error TEXT,
                UNIQUE(subscription_id,event_key))""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_webhook_due ON webhook_outbox(state,next_attempt_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS aurora_runtime_migrations(
                migration_key TEXT PRIMARY KEY, completed_at DOUBLE PRECISION NOT NULL,
                details_json JSONB NOT NULL DEFAULT '{}'::jsonb)""")



    @staticmethod
    def _queue_webhook_event(db, job_id: str, event_type: str) -> None:
        job = db.execute(
            "SELECT owner_digest,title,engine_type,state FROM aurora_creation_jobs WHERE job_id=%s",
            (job_id,),
        ).fetchone()
        if not job:
            return
        subscriptions = db.execute(
            "SELECT subscription_id FROM webhook_subscriptions WHERE owner_digest=%s AND active=TRUE",
            (job["owner_digest"],),
        ).fetchall()
        if not subscriptions:
            return
        now = time.time()
        payload = {
            "id": uuid.uuid4().hex, "type": event_type, "created_at": int(now),
            "data": {"job_id": job_id, "title": job["title"], "engine": job["engine_type"],
                     "state": job["state"], "status_url": f"/api/v1/jobs/{job_id}"},
        }
        event_key = f"{job_id}:{event_type}"
        encoded = json.dumps(payload, ensure_ascii=False)
        for subscription in subscriptions:
            db.execute("""INSERT INTO webhook_outbox
                (delivery_id,subscription_id,event_key,event_type,payload_json,state,attempts,
                 next_attempt_at,created_at,updated_at)
                VALUES(%s,%s,%s,%s,%s::jsonb,'queued',0,%s,%s,%s)
                ON CONFLICT(subscription_id,event_key) DO NOTHING""",
                (uuid.uuid4().hex, subscription["subscription_id"], event_key, event_type,
                 encoded, now, now, now))

    @staticmethod
    def _sync_agent_task(db, job_id: str, state: str, error: str | None = None,
                         worker_id: str | None = None, lease_token: str | None = None,
                         lease_expires_at: float | None = None, filename: str | None = None) -> None:
        """Keep the durable agent journal in the same transaction as its creation job."""
        table = db.execute("SELECT to_regclass('aurora_agent_tasks') AS table_name").fetchone()
        if not table or not table["table_name"]:
            return
        task = db.execute("SELECT task_id,state FROM aurora_agent_tasks WHERE job_id=%s", (job_id,)).fetchone()
        if not task or task["state"] in {"completed","failed","cancelled","rejected"}:
            return
        now = time.time()
        db.execute("UPDATE aurora_agent_tasks SET state=%s,updated_at=%s,error=%s WHERE task_id=%s",
                   (state,now,(error or "")[:500] or None,task["task_id"]))
        output = {"job_id":job_id,"job_state":state,"filename":filename}
        db.execute("""UPDATE aurora_agent_steps SET state=%s,updated_at=%s,output_json=%s::jsonb,
            error=%s,lease_owner=%s,lease_token=%s,lease_expires_at=%s
            WHERE task_id=%s AND action='creation_job'""",
            (state,now,json.dumps(output), (error or "")[:500] or None,worker_id,lease_token,
             lease_expires_at,task["task_id"]))
        if task["state"] != state:
            db.execute("""INSERT INTO aurora_agent_events(event_id,task_id,event_type,payload_json,created_at)
                VALUES(%s,%s,%s,%s::jsonb,%s)""",
                (uuid.uuid4().hex,task["task_id"],"task."+state,
                 json.dumps({"job_id":job_id,"error":(error or "")[:300] or None}),now))

    def migration_completed(self, migration_key: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT 1 FROM aurora_runtime_migrations WHERE migration_key=%s",
                             (str(migration_key),)).fetchone()
        return row is not None

    def mark_migration_completed(self, migration_key: str, details: dict[str, Any] | None = None) -> None:
        with self._connect() as db:
            db.execute("""INSERT INTO aurora_runtime_migrations(migration_key,completed_at,details_json)
                VALUES(%s,%s,%s::jsonb) ON CONFLICT(migration_key) DO NOTHING""",
                (str(migration_key),time.time(),json.dumps(details or {},ensure_ascii=False)))

    def migrate_from_sqlite(self, source_path: str | Path) -> dict[str, int]:
        """Copy a legacy SQLite queue; running jobs become failed, completed files are uploaded."""
        source = Path(source_path)
        if not source.exists():
            return {"jobs": 0, "completed": 0, "failed_running": 0}
        legacy = sqlite3.connect(str(source))
        legacy.row_factory = sqlite3.Row
        try:
            tables = {r["name"] for r in legacy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "creation_jobs" not in tables:
                return {"jobs": 0, "completed": 0, "failed_running": 0}
            columns = {r["name"] for r in legacy.execute("PRAGMA table_info(creation_jobs)")}
            rows = legacy.execute("SELECT * FROM creation_jobs").fetchall()
        finally:
            legacy.close()
        migrated = completed = failed_running = 0
        for row in rows:
            item = dict(row)
            state = item.get("state", "failed")
            result_path = item.get("result_path")
            if state == "running":
                state = "failed"
                item["error"] = "The job was interrupted during migration to the shared queue."
                failed_running += 1
            if state == "completed":
                candidate = Path(result_path).resolve() if result_path else None
                if (not self.artifact_store or candidate is None
                        or not candidate.is_relative_to(self.output_dir) or not candidate.is_file()):
                    state = "failed"
                    item["error"] = "The completed artifact could not be moved to shared object storage."
                    result_path = None
                else:
                    path = candidate
                    uploaded = self.artifact_store.upload_file(
                        path, tenant_id=item["owner_digest"], job_id=item["job_id"],
                        filename=item.get("filename") or path.name,
                        content_type=item.get("media_type") or "application/octet-stream",
                    )
                    result_path = "s3://" + str(uploaded["bucket"]) + "/" + str(uploaded["key"])
                    completed += 1
            request_data = item.get("request_json") or "{}"
            if isinstance(request_data, dict):
                request_data = json.dumps(request_data, ensure_ascii=False)
            with self._connect() as db:
                db.execute("""INSERT INTO aurora_creation_jobs
                    (job_id,owner_digest,state,request_json,title,engine_type,created_at,updated_at,
                     expires_at,result_path,filename,media_type,size_bytes,provider,artifact_status,
                     duration_ms,error,lease_token,lease_owner,lease_expires_at,attempts)
                    VALUES(%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,NULL,NULL,%s)
                    ON CONFLICT(job_id) DO NOTHING""",
                    (item["job_id"],item["owner_digest"],state,request_data,item.get("title",""),
                     item.get("engine_type",""),item.get("created_at",time.time()),
                     item.get("updated_at",time.time()),item.get("expires_at",time.time()+self.retention_seconds),
                     result_path,item.get("filename"),item.get("media_type"),item.get("size_bytes"),
                     item.get("provider"),item.get("artifact_status"),item.get("duration_ms"),
                     item.get("error"),item.get("attempts",0) if "attempts" in columns else 0))
                migrated += 1
            if result_path and str(result_path).startswith("s3://") and self.artifact_store:
                try:
                    Path(item["result_path"]).unlink(missing_ok=True)
                except OSError:
                    pass
        return {"jobs": migrated, "completed": completed, "failed_running": failed_running}

    def purge_expired(self) -> int:
        now = time.time()
        with self._connect() as db:
            rows = db.execute(
                "DELETE FROM aurora_creation_jobs WHERE expires_at < %s RETURNING result_path",
                (now,),
            ).fetchall()
        for row in rows:
            raw = row.get("result_path")
            if not raw:
                continue
            if str(raw).startswith("s3://") and self.artifact_store:
                try:
                    bucket_key = str(raw)[5:].split("/", 1)
                    if len(bucket_key) == 2 and bucket_key[0] == self.artifact_store.bucket:
                        self.artifact_store.delete(bucket_key[1])
                except Exception:
                    pass
                continue
            path = Path(raw).resolve()
            if path.is_relative_to(self.output_dir):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        return len(rows)

    def create(self, owner_id: str, request_data: dict[str, Any], title: str,
               engine_type: str, max_active: int = 40) -> str:
        self.purge_expired()
        owner, now, job_id = self._owner_digest(owner_id), time.time(), uuid.uuid4().hex
        with self._connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (owner,))
            active = db.execute(
                "SELECT COUNT(*) AS n FROM aurora_creation_jobs WHERE owner_digest=%s AND state IN ('queued','running')",
                (owner,),
            ).fetchone()["n"]
            if int(active) >= int(max_active):
                raise OverflowError("Your creation queue is full. Wait for an active job to finish.")
            db.execute("""
                INSERT INTO aurora_creation_jobs
                (job_id,owner_digest,state,request_json,title,engine_type,created_at,updated_at,expires_at)
                VALUES (%s,%s,'queued',%s::jsonb,%s,%s,%s,%s,%s)
            """, (job_id, owner, json.dumps(request_data, ensure_ascii=False),
                  str(title)[:200], str(engine_type)[:40], now, now, now+self.retention_seconds))
        return job_id

    def claim(self, job_id: str) -> dict[str, Any] | None:
        now = time.time()
        with self._connect() as db:
            row = db.execute("""
                UPDATE aurora_creation_jobs SET state='running',updated_at=%s,
                    attempts=attempts+1,lease_token=NULL,lease_owner='inline',lease_expires_at=NULL
                WHERE job_id=%s AND state='queued' RETURNING request_json
            """, (now, job_id)).fetchone()
            if row:
                self._sync_agent_task(db, job_id, "running", worker_id="inline")
        if not row:
            return None
        payload = row["request_json"]
        return payload if isinstance(payload, dict) else json.loads(payload)

    def claim_next(self, worker_id: str, lease_seconds: int = 180) -> dict[str, Any] | None:
        now, token = time.time(), uuid.uuid4().hex
        with self._connect() as db:
            row = db.execute("""
                SELECT job_id,request_json FROM aurora_creation_jobs
                WHERE state='queued' AND expires_at>%s
                ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED
            """, (now,)).fetchone()
            if not row:
                return None
            changed = db.execute("""
                UPDATE aurora_creation_jobs SET state='running',updated_at=%s,
                    attempts=attempts+1,lease_token=%s,lease_owner=%s,lease_expires_at=%s
                WHERE job_id=%s AND state='queued'
                RETURNING job_id
            """, (now, token, str(worker_id)[:120], now+max(30,int(lease_seconds)), row["job_id"])).fetchone()
            if not changed:
                return None
            self._sync_agent_task(db, row["job_id"], "running", worker_id=str(worker_id)[:120],
                                  lease_token=token, lease_expires_at=now+max(30,int(lease_seconds)))
        payload = row["request_json"]
        if not isinstance(payload, dict):
            payload = json.loads(payload)
        return {"job_id": row["job_id"], "payload": payload,
                "lease_token": token, "worker_id": str(worker_id)[:120]}

    def heartbeat(self, job_id: str, lease_token: str, lease_seconds: int = 180) -> bool:
        now = time.time()
        with self._connect() as db:
            row = db.execute("""
                UPDATE aurora_creation_jobs SET lease_expires_at=%s,updated_at=%s
                WHERE job_id=%s AND state='running' AND lease_token=%s
                RETURNING job_id
            """, (now+max(30,int(lease_seconds)), now, job_id, lease_token)).fetchone()
        return row is not None

    def recover_expired_leases(self) -> int:
        now = time.time()
        with self._connect() as db:
            rows = db.execute("""
                UPDATE aurora_creation_jobs SET state='failed',updated_at=%s,
                    error='The worker lease expired before the job completed.',
                    lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL
                WHERE state='running' AND lease_token IS NOT NULL AND lease_expires_at<=%s
                RETURNING job_id
            """, (now, now)).fetchall()
            for row in rows:
                self._queue_webhook_event(db, row["job_id"], "job.failed")
                self._sync_agent_task(db, row["job_id"], "failed", "The worker lease expired before the job completed.")
        return len(rows)

    def complete(self, job_id: str, result_path: str, filename: str, media_type: str,
                 size_bytes: int, provider: str | None, artifact_status: str,
                 duration_ms: int, lease_token: str | None = None) -> bool:
        path = Path(result_path).resolve()
        if not path.is_relative_to(self.output_dir) or not path.is_file():
            raise ValueError("Job artifact path is outside the managed output directory.")
        stored_path = str(path)
        uploaded = None
        if self.artifact_store:
            with self._connect() as db:
                owner = db.execute("SELECT owner_digest FROM aurora_creation_jobs WHERE job_id=%s", (job_id,)).fetchone()
            if not owner:
                return False
            uploaded = self.artifact_store.upload_file(
                path, tenant_id=owner["owner_digest"], job_id=job_id,
                filename=filename, content_type=media_type,
            )
            stored_path = "s3://" + str(uploaded["bucket"]) + "/" + str(uploaded["key"])
        now = time.time()
        with self._connect() as db:
            row = db.execute("""
                UPDATE aurora_creation_jobs SET state='completed',updated_at=%s,result_path=%s,
                    filename=%s,media_type=%s,size_bytes=%s,provider=%s,artifact_status=%s,
                    duration_ms=%s,error=NULL,lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL
                WHERE job_id=%s AND state='running'
                  AND ((lease_token IS NULL AND %s::text IS NULL) OR lease_token=%s)
                RETURNING job_id
            """, (now,stored_path,str(filename)[:255],str(media_type)[:120],int(size_bytes),
                  (provider or "")[:100],str(artifact_status)[:40],int(duration_ms),
                  job_id,lease_token,lease_token)).fetchone()
            if row:
                self._queue_webhook_event(db, job_id, "job.completed")
                self._sync_agent_task(db, job_id, "completed", filename=filename)
        if uploaded and not row:
            try:
                self.artifact_store.delete(str(uploaded["key"]))
            except Exception:
                pass
        if row and uploaded:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        return row is not None

    def fail(self, job_id: str, error: str, lease_token: str | None = None) -> bool:
        with self._connect() as db:
            row = db.execute("""
                UPDATE aurora_creation_jobs SET state='failed',updated_at=%s,error=%s,
                    lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL
                WHERE job_id=%s AND state='running'
                  AND ((lease_token IS NULL AND %s::text IS NULL) OR lease_token=%s)
                RETURNING job_id
            """, (time.time(),str(error)[:500],job_id,lease_token,lease_token)).fetchone()
            if row:
                self._queue_webhook_event(db, job_id, "job.failed")
                self._sync_agent_task(db, job_id, "failed", str(error)[:500])
        return row is not None

    def fail_queued(self, job_id: str, error: str) -> None:
        with self._connect() as db:
            row = db.execute("""
                UPDATE aurora_creation_jobs SET state='failed',updated_at=%s,error=%s
                WHERE job_id=%s AND state='queued' RETURNING job_id
            """, (time.time(),str(error)[:500],job_id)).fetchone()
            if row:
                self._queue_webhook_event(db, job_id, "job.failed")
                self._sync_agent_task(db, job_id, "failed", str(error)[:500])

    def cancel(self, owner_id: str, job_id: str) -> bool:
        with self._connect() as db:
            row = db.execute("""
                UPDATE aurora_creation_jobs SET state='cancelled',updated_at=%s
                WHERE job_id=%s AND owner_digest=%s AND state='queued' RETURNING job_id
            """, (time.time(),job_id,self._owner_digest(owner_id))).fetchone()
            if row:
                self._queue_webhook_event(db, job_id, "job.cancelled")
                self._sync_agent_task(db, job_id, "cancelled")
        return row is not None

    def fail_interrupted(self) -> int:
        with self._connect() as db:
            rows = db.execute("""
                UPDATE aurora_creation_jobs SET state='failed',updated_at=%s,
                    error='The server restarted before this job completed.'
                WHERE state='running' AND lease_token IS NULL RETURNING job_id
            """, (time.time(),)).fetchall()
            for row in rows:
                self._sync_agent_task(db, row["job_id"], "failed",
                                      "The server restarted before this job completed.")
        return len(rows)

    def queued_ids(self) -> list[str]:
        with self._connect() as db:
            rows = db.execute("SELECT job_id FROM aurora_creation_jobs WHERE state='queued' ORDER BY created_at").fetchall()
        return [row["job_id"] for row in rows]

    @staticmethod
    def _public_row(row: dict[str, Any]) -> dict[str, Any]:
        result = dict(row)
        for key in ("owner_digest","request_json","lease_token","lease_owner","lease_expires_at"):
            result.pop(key, None)
        for key in ("created_at","updated_at","expires_at"):
            if result.get(key) is not None:
                result[key] = int(result[key])
        return result

    def get(self, owner_id: str, job_id: str) -> dict[str, Any] | None:
        self.purge_expired()
        with self._connect() as db:
            row = db.execute("SELECT * FROM aurora_creation_jobs WHERE job_id=%s AND owner_digest=%s",
                             (job_id,self._owner_digest(owner_id))).fetchone()
        return self._public_row(row) if row else None

    def get_download(self, owner_id: str, job_id: str) -> dict[str, Any] | None:
        row = self.get(owner_id, job_id)
        if not row or row["state"] != "completed" or not row.get("result_path"):
            return None
        raw_path = str(row["result_path"])
        if raw_path.startswith("s3://"):
            if not self.artifact_store:
                return None
            bucket_key = raw_path[5:].split("/", 1)
            if len(bucket_key) != 2 or bucket_key[0] != self.artifact_store.bucket:
                return None
            return {**row, "object_key": bucket_key[1]}
        path = Path(raw_path).resolve()
        if not path.is_relative_to(self.output_dir) or not path.is_file():
            return None
        return {**row, "result_path": str(path)}

    def queue_snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._connect() as db:
            rows = db.execute("SELECT state,COUNT(*) AS n FROM aurora_creation_jobs WHERE state IN ('queued','running') GROUP BY state").fetchall()
            oldest = db.execute("SELECT MIN(created_at) AS oldest FROM aurora_creation_jobs WHERE state='queued'").fetchone()["oldest"]
        counts = {row["state"]:int(row["n"]) for row in rows}
        return {"queued":counts.get("queued",0),"running":counts.get("running",0),
                "oldest_queued_seconds":max(0,int(now-oldest)) if oldest else 0}

    def usage(self, owner_id: str) -> dict[str, Any]:
        with self._connect() as db:
            rows = db.execute("""
                SELECT state,COUNT(*) AS jobs,COALESCE(SUM(size_bytes),0) AS bytes
                FROM aurora_creation_jobs WHERE owner_digest=%s GROUP BY state
            """, (self._owner_digest(owner_id),)).fetchall()
        states = {row["state"]:{"jobs":int(row["jobs"]),"artifact_bytes":int(row["bytes"])} for row in rows}
        return {"queued":states.get("queued",{}).get("jobs",0),"running":states.get("running",{}).get("jobs",0),
                "completed":states.get("completed",{}).get("jobs",0),"failed":states.get("failed",{}).get("jobs",0),
                "artifact_bytes":sum(x["artifact_bytes"] for x in states.values()),
                "retention_hours":self.retention_seconds//3600}

    def event_details(self, job_id: str) -> dict[str, str] | None:
        with self._connect() as db:
            row = db.execute("SELECT owner_digest,title,engine_type,state FROM aurora_creation_jobs WHERE job_id=%s",
                             (job_id,)).fetchone()
        return {"owner_digest":row["owner_digest"],"title":row["title"],
                "engine_type":row["engine_type"],"state":row["state"]} if row else None
