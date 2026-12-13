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
            db.execute("""CREATE TABLE IF NOT EXISTS webhook_outbox (
                delivery_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, owner_digest TEXT NOT NULL,
                event_type TEXT NOT NULL, payload_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
                attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL, created_at REAL NOT NULL,
                updated_at REAL NOT NULL, last_status_code INTEGER, last_error TEXT,
                UNIQUE(job_id, event_type))""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_webhook_outbox_due ON webhook_outbox(state, next_attempt_at, created_at)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_webhook_outbox_job ON webhook_outbox(job_id, created_at)")

    def purge_expired(self) -> int:
        now = time.time()
        with self._connection() as db:
            rows = db.execute("SELECT job_id, result_path FROM creation_jobs WHERE expires_at < ?", (now,)).fetchall()
            for row in rows:
                db.execute("DELETE FROM webhook_outbox WHERE job_id=?", (row["job_id"],))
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
            self._queue_event(db, job_id, owner, "job.queued", {
                "job_id": job_id, "event": "job.queued", "state": "queued",
                "engine": engine_type[:40], "created_at": int(now),
            })
        return job_id

    def claim(self, job_id: str) -> dict[str, Any] | None:
        now = time.time()
        with self._connection() as db:
            cursor = db.execute(
                "UPDATE creation_jobs SET state='running', updated_at=? WHERE job_id=? AND state='queued'",
                (now, job_id),
            )
            if cursor.rowcount != 1:
                return None
            row = db.execute("SELECT request_json FROM creation_jobs WHERE job_id=?", (job_id,)).fetchone()
        return json.loads(row["request_json"]) if row else None

    def complete(self, job_id: str, result_path: str, filename: str, media_type: str, size_bytes: int,
                 provider: str | None, artifact_status: str, duration_ms: int) -> None:
        resolved = Path(result_path).resolve()
        if not resolved.is_relative_to(self.output_dir) or not resolved.is_file():
            raise ValueError("Job artifact path is outside the managed output directory.")
        with self._connection() as db:
            db.execute(
                """UPDATE creation_jobs SET state='completed', updated_at=?, result_path=?, filename=?,
                   media_type=?, size_bytes=?, provider=?, artifact_status=?, duration_ms=?, error=NULL
                   WHERE job_id=? AND state='running'""",
                (time.time(), str(resolved), filename[:255], media_type[:120], int(size_bytes),
                 (provider or "")[:100], artifact_status[:40], int(duration_ms), job_id),
            )
            row = db.execute("SELECT owner_digest, engine_type, updated_at FROM creation_jobs WHERE job_id=? AND state='completed'", (job_id,)).fetchone()
            if row:
                self._queue_event(db, job_id, row["owner_digest"], "job.completed", {
                    "job_id": job_id, "event": "job.completed", "state": "completed",
                    "engine": row["engine_type"], "filename": filename[:255],
                    "size_bytes": int(size_bytes), "provider": (provider or "")[:100],
                    "artifact_status": artifact_status[:40], "duration_ms": int(duration_ms),
                    "updated_at": int(row["updated_at"]),
                })

    def fail(self, job_id: str, error: str) -> None:
        with self._connection() as db:
            db.execute(
                "UPDATE creation_jobs SET state='failed', updated_at=?, error=? WHERE job_id=? AND state='running'",
                (time.time(), str(error)[:500], job_id),
            )
            row = db.execute("SELECT owner_digest, engine_type, updated_at FROM creation_jobs WHERE job_id=? AND state='failed'", (job_id,)).fetchone()
            if row:
                self._queue_event(db, job_id, row["owner_digest"], "job.failed", {
                    "job_id": job_id, "event": "job.failed", "state": "failed",
                    "engine": row["engine_type"], "error": str(error)[:250],
                    "updated_at": int(row["updated_at"]),
                })

    def fail_queued(self, job_id: str, error: str) -> None:
        with self._connection() as db:
            db.execute(
                "UPDATE creation_jobs SET state='failed', updated_at=?, error=? WHERE job_id=? AND state='queued'",
                (time.time(), str(error)[:500], job_id),
            )
            row = db.execute("SELECT owner_digest, engine_type, updated_at FROM creation_jobs WHERE job_id=? AND state='failed'", (job_id,)).fetchone()
            if row:
                self._queue_event(db, job_id, row["owner_digest"], "job.failed", {
                    "job_id": job_id, "event": "job.failed", "state": "failed",
                    "engine": row["engine_type"], "error": str(error)[:250],
                    "updated_at": int(row["updated_at"]),
                })

    def cancel(self, owner_id: str, job_id: str) -> bool:
        owner = self._owner_digest(owner_id)
        with self._connection() as db:
            cursor = db.execute(
                """UPDATE creation_jobs SET state='cancelled', updated_at=?
                   WHERE job_id=? AND owner_digest=? AND state='queued'""",
                (time.time(), job_id, owner),
            )
            if cursor.rowcount == 1:
                row = db.execute("SELECT engine_type, updated_at FROM creation_jobs WHERE job_id=?", (job_id,)).fetchone()
                self._queue_event(db, job_id, owner, "job.cancelled", {
                    "job_id": job_id, "event": "job.cancelled", "state": "cancelled",
                    "engine": row["engine_type"], "updated_at": int(row["updated_at"]),
                })
        return cursor.rowcount == 1

    def fail_interrupted(self) -> int:
        """Mark in-flight jobs failed transparently and atomically emit lifecycle events."""
        now = time.time()
        with self._connection() as db:
            rows = db.execute("SELECT job_id, owner_digest, engine_type FROM creation_jobs WHERE state='running'").fetchall()
            db.execute(
                """UPDATE creation_jobs SET state='failed', updated_at=?,
                   error='The server restarted before this job completed.' WHERE state='running'""",
                (now,),
            )
            for row in rows:
                self._queue_event(db, row["job_id"], row["owner_digest"], "job.failed", {
                    "job_id": row["job_id"], "event": "job.failed", "state": "failed",
                    "engine": row["engine_type"], "error": "The server restarted before this job completed.",
                    "updated_at": int(now),
                })
        return len(rows)


    @staticmethod
    def _queue_event(db: sqlite3.Connection, job_id: str, owner_digest: str, event_type: str,
                     payload: dict[str, Any]) -> None:
        now = time.time()
        db.execute(
            """INSERT OR IGNORE INTO webhook_outbox
               (delivery_id, job_id, owner_digest, event_type, payload_json, state, attempts,
                next_attempt_at, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'queued', 0, ?, ?, ?)""",
            (uuid.uuid4().hex, job_id, owner_digest, event_type,
             json.dumps(payload, ensure_ascii=False), now, now, now),
        )

    def claim_webhook(self, lease_seconds: int = 60) -> dict[str, Any] | None:
        now = time.time()
        with self._connection() as db:
            row = db.execute(
                """SELECT * FROM webhook_outbox
                   WHERE (state='queued' AND next_attempt_at<=?)
                      OR (state='delivering' AND updated_at<?)
                   ORDER BY created_at LIMIT 1""",
                (now, now - max(10, lease_seconds)),
            ).fetchone()
            if not row:
                return None
            changed = db.execute(
                """UPDATE webhook_outbox SET state='delivering', attempts=attempts+1, updated_at=?
                   WHERE delivery_id=? AND ((state='queued' AND next_attempt_at<=?)
                     OR (state='delivering' AND updated_at<?))""",
                (now, row["delivery_id"], now, now - max(10, lease_seconds)),
            )
            if changed.rowcount != 1:
                return None
            claimed = db.execute("SELECT * FROM webhook_outbox WHERE delivery_id=?", (row["delivery_id"],)).fetchone()
        result = dict(claimed)
        result["payload"] = json.loads(result.pop("payload_json"))
        return result

    def webhook_delivered(self, delivery_id: str, status_code: int) -> None:
        with self._connection() as db:
            db.execute(
                """UPDATE webhook_outbox SET state='delivered', last_status_code=?, last_error=NULL, updated_at=?
                   WHERE delivery_id=? AND state='delivering'""",
                (int(status_code), time.time(), delivery_id),
            )

    def webhook_skipped(self, delivery_id: str, reason: str) -> None:
        with self._connection() as db:
            db.execute(
                """UPDATE webhook_outbox SET state='skipped', last_error=?, updated_at=?
                   WHERE delivery_id=? AND state='delivering'""",
                (str(reason)[:300], time.time(), delivery_id),
            )

    def webhook_retry(self, delivery_id: str, attempts: int, error: str,
                      status_code: int | None = None, max_attempts: int = 8) -> str:
        now = time.time()
        state = "failed" if attempts >= max_attempts else "queued"
        delay = min(3600, 5 * (2 ** max(0, attempts - 1)))
        with self._connection() as db:
            db.execute(
                """UPDATE webhook_outbox SET state=?, next_attempt_at=?, last_status_code=?,
                   last_error=?, updated_at=? WHERE delivery_id=? AND state='delivering'""",
                (state, now + delay, status_code, str(error)[:300], now, delivery_id),
            )
        return state

    def webhook_deliveries(self, owner_id: str, job_id: str) -> list[dict[str, Any]] | None:
        owner = self._owner_digest(owner_id)
        with self._connection() as db:
            owned = db.execute("SELECT 1 FROM creation_jobs WHERE job_id=? AND owner_digest=?", (job_id, owner)).fetchone()
            if not owned:
                return None
            rows = db.execute(
                """SELECT delivery_id, event_type, state, attempts, next_attempt_at, created_at,
                          updated_at, last_status_code, last_error
                   FROM webhook_outbox WHERE job_id=? AND owner_digest=? ORDER BY created_at""",
                (job_id, owner),
            ).fetchall()
        return [dict(row) for row in rows]

    def retry_webhook_delivery(self, owner_id: str, job_id: str, delivery_id: str) -> bool:
        owner = self._owner_digest(owner_id)
        now = time.time()
        with self._connection() as db:
            cursor = db.execute(
                """UPDATE webhook_outbox SET state='queued', attempts=0, next_attempt_at=?,
                   last_status_code=NULL, last_error=NULL, updated_at=?
                   WHERE delivery_id=? AND job_id=? AND owner_digest=? AND state='failed'""",
                (now, now, delivery_id, job_id, owner),
            )
        return cursor.rowcount == 1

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
