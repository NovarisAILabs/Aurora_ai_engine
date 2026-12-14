"""PostgreSQL-backed tenant-scoped agent approvals and durable execution journal.

The first execution adapter deliberately delegates artifact generation to the
existing shared creation-job queue. It journals that handoff as a durable step;
it does not claim to be a general-purpose autonomous tool runner.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


class PostgresAgentStore:
    backend = "postgresql"

    def __init__(self, database_url: str, retention_hours: int = 24, connect_timeout: int = 10):
        if not database_url:
            raise ValueError("AURORA_SHARED_DATABASE_URL is required for PostgreSQL agents.")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("PostgreSQL agents require psycopg 3.") from exc
        self._psycopg, self._dict_row = psycopg, dict_row
        self.database_url = database_url
        self.connect_timeout = max(2, min(30, int(connect_timeout)))
        self.retention_seconds = max(1, int(retention_hours)) * 3600
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS aurora_agent_tasks (
                task_id TEXT PRIMARY KEY, owner_digest TEXT NOT NULL, goal TEXT NOT NULL,
                request_json JSONB NOT NULL, state TEXT NOT NULL,
                created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
                expires_at DOUBLE PRECISION NOT NULL, job_id TEXT, error TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS aurora_agent_owner_idx ON aurora_agent_tasks(owner_digest,created_at DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS aurora_agent_expiry_idx ON aurora_agent_tasks(expires_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS aurora_agent_steps (
                step_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES aurora_agent_tasks(task_id) ON DELETE CASCADE,
                ordinal INTEGER NOT NULL, action TEXT NOT NULL, state TEXT NOT NULL,
                input_json JSONB NOT NULL, output_json JSONB, idempotency_key TEXT NOT NULL,
                requires_approval BOOLEAN NOT NULL DEFAULT FALSE,
                attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 1,
                lease_token TEXT, lease_owner TEXT, lease_expires_at DOUBLE PRECISION,
                created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
                error TEXT, UNIQUE(task_id,ordinal), UNIQUE(task_id,idempotency_key))""")
            db.execute("ALTER TABLE aurora_agent_steps ADD COLUMN IF NOT EXISTS requires_approval BOOLEAN NOT NULL DEFAULT FALSE")
            db.execute("CREATE INDEX IF NOT EXISTS aurora_agent_steps_claim_idx ON aurora_agent_steps(state,created_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS aurora_agent_events (
                event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES aurora_agent_tasks(task_id) ON DELETE CASCADE,
                event_type TEXT NOT NULL, payload_json JSONB NOT NULL, created_at DOUBLE PRECISION NOT NULL)""")

    def _connect(self):
        return self._psycopg.connect(self.database_url, connect_timeout=self.connect_timeout, row_factory=self._dict_row)

    @staticmethod
    def _owner(owner: str) -> str:
        return hashlib.sha256(str(owner).encode("utf-8")).hexdigest()

    @staticmethod
    def _public(row):
        return {"approval_id": row["task_id"], "task_id": row["task_id"], "goal": row["goal"],
                "state": row["state"], "created_at": int(row["created_at"]),
                "updated_at": int(row["updated_at"]), "expires_at": int(row["expires_at"]),
                "job_id": row.get("job_id"), "error": row.get("error")}

    def create(self, owner: str, goal: str, request: dict[str, Any]) -> dict[str, Any]:
        now, task_id = time.time(), uuid.uuid4().hex
        digest = self._owner(owner)
        with self._connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (digest,))
            db.execute("DELETE FROM aurora_agent_tasks WHERE expires_at < %s", (now,))
            active = db.execute("SELECT COUNT(*) AS n FROM aurora_agent_tasks WHERE owner_digest=%s AND state IN ('awaiting_approval','approved','queued','running','waiting_approval')", (digest,)).fetchone()["n"]
            if int(active) >= 25:
                raise OverflowError("Too many pending agent tasks. Resolve an existing task first.")
            db.execute("""INSERT INTO aurora_agent_tasks
                (task_id,owner_digest,goal,request_json,state,created_at,updated_at,expires_at)
                VALUES(%s,%s,%s,%s::jsonb,'awaiting_approval',%s,%s,%s)""",
                (task_id,digest,str(goal)[:1000],json.dumps(request,ensure_ascii=False),now,now,now+self.retention_seconds))
            self._event(db, task_id, "task.awaiting_approval", {"goal": str(goal)[:1000]})
        return {"approval_id":task_id,"task_id":task_id,"goal":goal,"state":"awaiting_approval",
                "created_at":int(now),"updated_at":int(now),"expires_at":int(now+self.retention_seconds),"job_id":None}

    def get(self, owner: str, approval_id: str):
        with self._connect() as db:
            row = db.execute("SELECT * FROM aurora_agent_tasks WHERE task_id=%s AND owner_digest=%s AND expires_at>%s",
                             (approval_id,self._owner(owner),time.time())).fetchone()
            if not row:
                return None
            result = self._public(row)
            payload = row["request_json"]
            result["request"] = payload if isinstance(payload,dict) else json.loads(payload)
            steps = db.execute("SELECT ordinal,action,state,requires_approval,input_json,output_json,attempts,max_attempts,error,created_at,updated_at FROM aurora_agent_steps WHERE task_id=%s ORDER BY ordinal",
                               (approval_id,)).fetchall()
            result["steps"] = [dict(s) for s in steps]
            return result

    def approve(self, owner: str, approval_id: str):
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_tasks SET state='approved',updated_at=%s
                WHERE task_id=%s AND owner_digest=%s AND state='awaiting_approval' AND expires_at>%s
                RETURNING *""", (now,approval_id,self._owner(owner),now)).fetchone()
            if not row:
                return None
            self._event(db, approval_id, "task.approved", {})
            result = self._public(row)
            payload = row["request_json"]
            result["request"] = payload if isinstance(payload,dict) else json.loads(payload)
            result["steps"] = []
            return result

    def reject(self, owner: str, approval_id: str) -> bool:
        now=time.time()
        with self._connect() as db:
            row=db.execute("""UPDATE aurora_agent_tasks SET state='rejected',updated_at=%s
                WHERE task_id=%s AND owner_digest=%s AND state='awaiting_approval' RETURNING task_id""",
                (now,approval_id,self._owner(owner))).fetchone()
            if row: self._event(db,approval_id,"task.rejected",{})
        return row is not None

    def mark_submitted(self, approval_id: str, job_id: str):
        now=time.time()
        with self._connect() as db:
            row=db.execute("""UPDATE aurora_agent_tasks SET state='queued',job_id=%s,updated_at=%s
                WHERE task_id=%s AND state='approved' RETURNING task_id""",(job_id,now,approval_id)).fetchone()
            if not row: return False
            step_id=uuid.uuid4().hex
            db.execute("""INSERT INTO aurora_agent_steps
                (step_id,task_id,ordinal,action,state,input_json,idempotency_key,attempts,max_attempts,created_at,updated_at)
                VALUES(%s,%s,1,'creation_job','queued',%s::jsonb,%s,0,1,%s,%s)
                ON CONFLICT(task_id,ordinal) DO NOTHING""",
                (step_id,approval_id,json.dumps({"job_id":job_id}),"creation-job:"+job_id,now,now))
            self._event(db,approval_id,"task.queued",{"job_id":job_id,"step_id":step_id})
            return True

    def mark_failed(self, approval_id: str):
        now=time.time()
        with self._connect() as db:
            db.execute("UPDATE aurora_agent_tasks SET state='failed',updated_at=%s,error='Task handoff failed.' WHERE task_id=%s AND state IN ('approved','queued')",(now,approval_id))
            db.execute("UPDATE aurora_agent_steps SET state='failed',updated_at=%s,error='Task handoff failed.' WHERE task_id=%s AND state='queued'",(now,approval_id))
            self._event(db,approval_id,"task.failed",{"reason":"handoff_failed"})


    def cancel(self, owner: str, approval_id: str) -> bool:
        now=time.time()
        with self._connect() as db:
            row=db.execute("""UPDATE aurora_agent_tasks SET state='cancelled',updated_at=%s
                WHERE task_id=%s AND owner_digest=%s AND state IN ('awaiting_approval','queued','approved')
                RETURNING task_id""",(now,approval_id,self._owner(owner))).fetchone()
            if not row:
                return False
            db.execute("UPDATE aurora_agent_steps SET state='cancelled',updated_at=%s WHERE task_id=%s AND state='queued'",
                       (now,approval_id))
            self._event(db,approval_id,"task.cancelled",{})
        return True

    def sync_job_status(self, approval_id: str, job: dict[str, Any] | None):
        if not job: return
        state_map={"queued":"queued","running":"running","completed":"completed","failed":"failed","cancelled":"cancelled"}
        state=state_map.get(job.get("state"))
        if not state: return
        now=time.time()
        with self._connect() as db:
            row=db.execute("SELECT state FROM aurora_agent_tasks WHERE task_id=%s",(approval_id,)).fetchone()
            if not row or row["state"] in {"completed","failed","cancelled","rejected"}: return
            db.execute("UPDATE aurora_agent_tasks SET state=%s,updated_at=%s,error=%s WHERE task_id=%s",
                       (state,now,(job.get("error") or "")[:500] or None,approval_id))
            step_state=state
            db.execute("UPDATE aurora_agent_steps SET state=%s,updated_at=%s,output_json=%s::jsonb,error=%s WHERE task_id=%s AND ordinal=1",
                       (step_state,now,json.dumps({"job_state":state,"filename":job.get("filename")}), (job.get("error") or "")[:500] or None,approval_id))
            if row["state"] != state:
                self._event(db,approval_id,"task."+state,{"job_id":job.get("job_id")})

    @staticmethod
    def _event(db, task_id: str, event_type: str, payload: dict):
        db.execute("INSERT INTO aurora_agent_events(event_id,task_id,event_type,payload_json,created_at) VALUES(%s,%s,%s,%s::jsonb,%s)",
                   (uuid.uuid4().hex,task_id,event_type,json.dumps(payload,ensure_ascii=False),time.time()))

    def migrate_from_sqlite(self, source_path: str | Path) -> dict[str,int]:
        source=Path(source_path)
        if not source.exists(): return {"tasks":0,"steps":0}
        legacy=sqlite3.connect(str(source)); legacy.row_factory=sqlite3.Row
        try:
            tables={r["name"] for r in legacy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "agent_approvals" not in tables: return {"tasks":0,"steps":0}
            rows=legacy.execute("SELECT * FROM agent_approvals").fetchall()
        finally: legacy.close()
        migrated=0; now=time.time()
        with self._connect() as db:
            for row in rows:
                item=dict(row)
                state=item["state"]
                if state=="approved":
                    state="failed"
                elif state=="submitted":
                    state="queued"
                db.execute("""INSERT INTO aurora_agent_tasks
                    (task_id,owner_digest,goal,request_json,state,created_at,updated_at,expires_at,job_id,error)
                    VALUES(%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(task_id) DO NOTHING""",
                    (item["approval_id"],item["owner_digest"],item["goal"],item["request_json"],state,
                     item["created_at"],item["updated_at"],item["expires_at"],item.get("job_id"),
                     "Legacy approved task requires resubmission after migration." if item["state"]=="approved" else None))
                if state == "queued" and item.get("job_id"):
                    step_id=uuid.uuid4().hex
                    db.execute("""INSERT INTO aurora_agent_steps
                        (step_id,task_id,ordinal,action,state,input_json,idempotency_key,attempts,max_attempts,created_at,updated_at)
                        VALUES(%s,%s,1,'creation_job','queued',%s::jsonb,%s,0,1,%s,%s)
                        ON CONFLICT(task_id,ordinal) DO NOTHING""",
                        (step_id,item["approval_id"],json.dumps({"job_id":item["job_id"]}),
                         "creation-job:"+item["job_id"],item["created_at"],item["updated_at"]))
                migrated+=1
        return {"tasks":migrated,"steps":0}
