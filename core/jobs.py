"""SQLite-backed asynchronous creation job store.

The store persists job state and opaque artifact paths. It never stores API keys.
Ownership is represented by a SHA-256 digest of the authenticated tenant identity.
"""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from core.runtime import safe_unlink


class JobStore:
    def __init__(self, database_path: str | Path, output_dir: str | Path, retention_hours: int = 24) -> None:
        self.database_path = Path(database_path)
        self.output_dir = Path(output_dir).resolve()
        self.retention_seconds = max(1, retention_hours) * 3600
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.database_path.parent.chmod(0o700)
        except OSError:
            pass
        self._initialize()
        try:
            self.database_path.chmod(0o600)
        except OSError:
            pass

    @staticmethod
    def _owner_digest(owner_id: str) -> str:
        return hashlib.sha256(str(owner_id).encode("utf-8")).hexdigest()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.database_path), timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS creation_jobs (
                    job_id TEXT PRIMARY KEY,
                    owner_digest TEXT NOT NULL,
                    state TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    title TEXT NOT NULL,
                    engine_type TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    result_path TEXT,
                    filename TEXT,
                    media_type TEXT,
                    size_bytes INTEGER,
                    provider TEXT,
                    artifact_status TEXT,
                    duration_ms INTEGER,
                    error TEXT
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS idx_creation_jobs_owner ON creation_jobs(owner_digest, created_at DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_creation_jobs_expiry ON creation_jobs(expires_at)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_creation_jobs_state ON creation_jobs(state, created_at)")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(creation_jobs)").fetchall()}
            for name, declaration in {"lease_token":"TEXT","lease_owner":"TEXT","lease_expires_at":"REAL","attempts":"INTEGER NOT NULL DEFAULT 0"}.items():
                if name not in columns: db.execute(f"ALTER TABLE creation_jobs ADD COLUMN {name} {declaration}")
            db.execute("CREATE INDEX IF NOT EXISTS idx_creation_jobs_lease ON creation_jobs(state, lease_expires_at)")


    @staticmethod
    def _queue_webhook_event(db: sqlite3.Connection, job_id: str, event_type: str) -> None:
        """Insert lifecycle events in the same SQLite transaction as job state changes."""
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='webhook_subscriptions'"
        ).fetchone()
        if not exists:
            return
        job = db.execute(
            "SELECT owner_digest, title, engine_type, state FROM creation_jobs WHERE job_id=?",
            (job_id,),
        ).fetchone()
        if not job:
            return
        subscriptions = db.execute(
            "SELECT subscription_id FROM webhook_subscriptions WHERE owner_digest=? AND active=1",
            (job["owner_digest"],),
        ).fetchall()
        if not subscriptions:
            return
        now = time.time()
        event_type = str(event_type)
        payload = {
            "id": uuid.uuid4().hex,
            "type": event_type,
            "created_at": int(now),
            "data": {
                "job_id": job_id,
                "title": job["title"],
                "engine": job["engine_type"],
                "state": job["state"],
                "status_url": f"/api/v1/jobs/{job_id}",
            },
        }
        event_key = f"{job_id}:{event_type}"
        for subscription in subscriptions:
            db.execute(
                """INSERT OR IGNORE INTO webhook_outbox
                   (delivery_id, subscription_id, event_key, event_type, payload_json, state,
                    attempts, next_attempt_at, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'queued', 0, ?, ?, ?)""",
                (uuid.uuid4().hex, subscription["subscription_id"], event_key, event_type,
                 json.dumps(payload, ensure_ascii=False), now, now, now),
            )

    def purge_expired(self) -> int:
        now = time.time()
        with self._connection() as db:
            rows = db.execute(
                "SELECT result_path FROM creation_jobs WHERE expires_at < ?", (now,)
            ).fetchall()
            db.execute("DELETE FROM creation_jobs WHERE expires_at < ?", (now,))
        for row in rows:
            safe_unlink(Path(row["result_path"]) if row["result_path"] else None)
        return len(rows)

    def create(self, owner_id: str, request_data: dict[str, Any], title: str, engine_type: str, max_active: int = 40) -> str:
        self.purge_expired()
        owner = self._owner_digest(owner_id)
        now = time.time()
        job_id = uuid.uuid4().hex
        with self._connection() as db:
            active = db.execute(
                "SELECT COUNT(*) AS n FROM creation_jobs WHERE owner_digest=? AND state IN ('queued','running')",
                (owner,),
            ).fetchone()["n"]
            if active >= max_active:
                raise OverflowError("Your creation queue is full. Wait for an active job to finish.")
            db.execute(
                """INSERT INTO creation_jobs
                   (job_id, owner_digest, state, request_json, title, engine_type, created_at, updated_at, expires_at)
                   VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?)""",
                (job_id, owner, json.dumps(request_data, ensure_ascii=False), title[:200], engine_type[:40],
                 now, now, now + self.retention_seconds),
            )
        return job_id

    def claim(self, job_id: str) -> dict[str, Any] | None:
        now=time.time()
        with self._connection() as db:
            cur=db.execute("UPDATE creation_jobs SET state='running',updated_at=?,attempts=attempts+1,lease_token=NULL,lease_owner='inline',lease_expires_at=NULL WHERE job_id=? AND state='queued'",(now,job_id))
            if cur.rowcount != 1: return None
            row=db.execute("SELECT request_json FROM creation_jobs WHERE job_id=?",(job_id,)).fetchone()
        return json.loads(row["request_json"]) if row else None

    def claim_next(self, worker_id: str, lease_seconds: int = 180) -> dict[str, Any] | None:
        now,token=time.time(),uuid.uuid4().hex
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT job_id,request_json FROM creation_jobs WHERE state='queued' AND expires_at>? ORDER BY created_at LIMIT 1",(now,)).fetchone()
            if row is None: return None
            cur=db.execute("UPDATE creation_jobs SET state='running',updated_at=?,attempts=attempts+1,lease_token=?,lease_owner=?,lease_expires_at=? WHERE job_id=? AND state='queued'",(now,token,str(worker_id)[:120],now+max(30,int(lease_seconds)),row["job_id"]))
            if cur.rowcount != 1: return None
        return {"job_id":row["job_id"],"payload":json.loads(row["request_json"]),"lease_token":token,"worker_id":str(worker_id)[:120]}

    def heartbeat(self, job_id: str, lease_token: str, lease_seconds: int = 180) -> bool:
        now=time.time()
        with self._connection() as db:
            cur=db.execute("UPDATE creation_jobs SET lease_expires_at=?,updated_at=? WHERE job_id=? AND state='running' AND lease_token=?",(now+max(30,int(lease_seconds)),now,job_id,lease_token))
        return cur.rowcount == 1

    def recover_expired_leases(self) -> int:
        now=time.time()
        with self._connection() as db:
            rows=db.execute("SELECT job_id FROM creation_jobs WHERE state='running' AND lease_token IS NOT NULL AND lease_expires_at<=?",(now,)).fetchall()
            count=0
            for row in rows:
                cur=db.execute("UPDATE creation_jobs SET state='failed',updated_at=?,error='The worker lease expired before the job completed.',lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL WHERE job_id=? AND state='running' AND lease_expires_at<=?",(now,row["job_id"],now))
                if cur.rowcount == 1:
                    count+=1
                    self._queue_webhook_event(db,row["job_id"],"job.failed")
        return count

    def complete(self, job_id: str, result_path: str, filename: str, media_type: str, size_bytes: int,
                 provider: str | None, artifact_status: str, duration_ms: int, lease_token: str | None = None) -> bool:
        resolved = Path(result_path).resolve()
        if not resolved.is_relative_to(self.output_dir) or not resolved.is_file():
            raise ValueError("Job artifact path is outside the managed output directory.")
        with self._connection() as db:
            cursor = db.execute(
                """UPDATE creation_jobs SET state='completed', updated_at=?, result_path=?, filename=?,
                   media_type=?, size_bytes=?, provider=?, artifact_status=?, duration_ms=?, error=NULL,
                   lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL
                   WHERE job_id=? AND state='running' AND ((lease_token IS NULL AND ? IS NULL) OR lease_token=?)""",
                (time.time(), str(resolved), filename[:255], media_type[:120], int(size_bytes),
                 (provider or "")[:100], artifact_status[:40], int(duration_ms), job_id, lease_token, lease_token),
            )
            if cursor.rowcount == 1:
                self._queue_webhook_event(db, job_id, "job.completed")
        return cursor.rowcount == 1

    def fail(self, job_id: str, error: str, lease_token: str | None = None) -> bool:
        with self._connection() as db:
            cursor = db.execute(
                """UPDATE creation_jobs SET state='failed',updated_at=?,error=?,lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL WHERE job_id=? AND state='running' AND ((lease_token IS NULL AND ? IS NULL) OR lease_token=?)""",
                (time.time(), str(error)[:500], job_id, lease_token, lease_token),
            )
            if cursor.rowcount == 1:
                self._queue_webhook_event(db, job_id, "job.failed")
        return cursor.rowcount == 1

    def fail_queued(self, job_id: str, error: str) -> None:
        with self._connection() as db:
            cursor = db.execute(
                "UPDATE creation_jobs SET state='failed', updated_at=?, error=? WHERE job_id=? AND state='queued'",
                (time.time(), str(error)[:500], job_id),
            )
            if cursor.rowcount == 1:
                self._queue_webhook_event(db, job_id, "job.failed")

    def cancel(self, owner_id: str, job_id: str) -> bool:
        owner = self._owner_digest(owner_id)
        with self._connection() as db:
            cursor = db.execute(
                """UPDATE creation_jobs SET state='cancelled', updated_at=?
                   WHERE job_id=? AND owner_digest=? AND state='queued'""",
                (time.time(), job_id, owner),
            )
            if cursor.rowcount == 1:
                self._queue_webhook_event(db, job_id, "job.cancelled")
        return cursor.rowcount == 1

    def fail_interrupted(self) -> int:
        """Mark jobs interrupted by a prior process shutdown; never pretend they resumed."""
        now = time.time()
        with self._connection() as db:
            rows = db.execute("SELECT job_id FROM creation_jobs WHERE state='running' AND lease_token IS NULL").fetchall()
            cursor = db.execute(
                """UPDATE creation_jobs SET state='failed', updated_at=?,
                   error='The server restarted before this job completed.',
                   lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL
                   WHERE state='running' AND lease_token IS NULL""",
                (now,),
            )
            for row in rows:
                self._queue_webhook_event(db, row["job_id"], "job.failed")
        return cursor.rowcount

    def queued_ids(self) -> list[str]:
        with self._connection() as db:
            return [row["job_id"] for row in db.execute(
                "SELECT job_id FROM creation_jobs WHERE state='queued' ORDER BY created_at"
            ).fetchall()]

    def get(self, owner_id: str, job_id: str) -> dict[str, Any] | None:
        self.purge_expired()
        owner = self._owner_digest(owner_id)
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM creation_jobs WHERE job_id=? AND owner_digest=?",
                (job_id, owner),
            ).fetchone()
        return self._public_row(row) if row else None

    def get_download(self, owner_id: str, job_id: str) -> dict[str, Any] | None:
        row = self.get(owner_id, job_id)
        if not row or row["state"] != "completed":
            return None
        path = Path(row["result_path"]).resolve()
        if not path.is_relative_to(self.output_dir) or not path.is_file():
            return None
        return {**row, "result_path": str(path)}

    def queue_snapshot(self) -> dict[str, Any]:
        now=time.time()
        with self._connection() as db:
            rows=db.execute("SELECT state,COUNT(*) n FROM creation_jobs WHERE state IN ('queued','running') GROUP BY state").fetchall()
            oldest=db.execute("SELECT MIN(created_at) FROM creation_jobs WHERE state='queued'").fetchone()[0]
        counts={row["state"]:int(row["n"]) for row in rows}
        return {"queued":counts.get("queued",0),"running":counts.get("running",0),"oldest_queued_seconds":max(0,int(now-oldest)) if oldest else 0}

    def usage(self, owner_id: str) -> dict[str, Any]:
        owner = self._owner_digest(owner_id)
        with self._connection() as db:
            rows = db.execute(
                """SELECT state, COUNT(*) AS jobs, COALESCE(SUM(size_bytes),0) AS bytes
                   FROM creation_jobs WHERE owner_digest=? GROUP BY state""",
                (owner,),
            ).fetchall()
        states = {row["state"]: {"jobs": int(row["jobs"]), "artifact_bytes": int(row["bytes"])} for row in rows}
        return {
            "queued": states.get("queued", {"jobs": 0, "artifact_bytes": 0})["jobs"],
            "running": states.get("running", {"jobs": 0, "artifact_bytes": 0})["jobs"],
            "completed": states.get("completed", {"jobs": 0, "artifact_bytes": 0})["jobs"],
            "failed": states.get("failed", {"jobs": 0, "artifact_bytes": 0})["jobs"],
            "artifact_bytes": sum(item["artifact_bytes"] for item in states.values()),
            "retention_hours": self.retention_seconds // 3600,
        }

    @staticmethod
    def _public_row(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result.pop("owner_digest", None)
        result.pop("request_json", None)
        result.pop("lease_token", None)
        result.pop("lease_owner", None)
        result.pop("lease_expires_at", None)
        result["created_at"] = int(result["created_at"])
        result["updated_at"] = int(result["updated_at"])
        result["expires_at"] = int(result["expires_at"])
        return result

    def event_details(self, job_id: str) -> dict[str, str] | None:
        """Return minimal event metadata without exposing request payloads or tenant IDs."""
        with self._connection() as db:
            row = db.execute(
                "SELECT owner_digest, title, engine_type, state FROM creation_jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        return {"owner_digest": row["owner_digest"], "title": row["title"],
                "engine_type": row["engine_type"], "state": row["state"]}
