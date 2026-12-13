"""Persistent, tenant-scoped approval gate for bounded AURORA creation jobs."""
from __future__ import annotations
import hashlib, json, sqlite3, time, uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

class AgentApprovalStore:
    """Persist proposed jobs until their owning tenant explicitly approves them."""
    def __init__(self, database_path: str | Path, retention_hours: int = 24) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_seconds = max(1, int(retention_hours)) * 3600
        try: self.database_path.parent.chmod(0o700)
        except OSError: pass
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS agent_approvals (
                approval_id TEXT PRIMARY KEY, owner_digest TEXT NOT NULL, goal TEXT NOT NULL,
                request_json TEXT NOT NULL, state TEXT NOT NULL, created_at REAL NOT NULL,
                updated_at REAL NOT NULL, expires_at REAL NOT NULL, job_id TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_agent_approval_owner ON agent_approvals(owner_digest, created_at DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_agent_approval_expiry ON agent_approvals(expires_at)")
        try: self.database_path.chmod(0o600)
        except OSError: pass

    @contextmanager
    def _connect(self):
        db=sqlite3.connect(str(self.database_path),timeout=10); db.row_factory=sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        try: yield db; db.commit()
        except Exception: db.rollback(); raise
        finally: db.close()

    @staticmethod
    def _owner(owner: str) -> str:
        return hashlib.sha256(str(owner).encode("utf-8")).hexdigest()

    def _purge(self, db):
        db.execute("DELETE FROM agent_approvals WHERE expires_at < ?",(time.time(),))

    def create(self, owner: str, goal: str, request: dict[str,Any]) -> dict[str,Any]:
        now=time.time(); approval_id=uuid.uuid4().hex
        with self._connect() as db:
            self._purge(db)
            active=db.execute("SELECT COUNT(*) AS n FROM agent_approvals WHERE owner_digest=? AND state='awaiting_approval'",(self._owner(owner),)).fetchone()["n"]
            if active>=25: raise OverflowError("Too many pending agent approvals. Resolve an existing approval first.")
            db.execute("""INSERT INTO agent_approvals
                (approval_id,owner_digest,goal,request_json,state,created_at,updated_at,expires_at)
                VALUES(?,?,?,?,?,?,?,?)""",
                (approval_id,self._owner(owner),goal[:1000],json.dumps(request,ensure_ascii=False),"awaiting_approval",now,now,now+self.retention_seconds))
        return {"approval_id":approval_id,"goal":goal,"state":"awaiting_approval","created_at":int(now),"expires_at":int(now+self.retention_seconds)}

    def get(self, owner: str, approval_id: str):
        with self._connect() as db:
            self._purge(db)
            row=db.execute("SELECT approval_id,goal,request_json,state,created_at,updated_at,expires_at,job_id FROM agent_approvals WHERE approval_id=? AND owner_digest=?",(approval_id,self._owner(owner))).fetchone()
        if not row:
            return None
        result = self._public(row)
        result["request"] = json.loads(row["request_json"])
        return result

    def approve(self, owner: str, approval_id: str):
        with self._connect() as db:
            self._purge(db)
            cur=db.execute("UPDATE agent_approvals SET state='approved',updated_at=? WHERE approval_id=? AND owner_digest=? AND state='awaiting_approval'",(time.time(),approval_id,self._owner(owner)))
            if cur.rowcount!=1: return None
            row=db.execute("SELECT * FROM agent_approvals WHERE approval_id=? AND owner_digest=?",(approval_id,self._owner(owner))).fetchone()
        result=self._public(row); result["request"]=json.loads(row["request_json"]); return result

    def reject(self, owner: str, approval_id: str) -> bool:
        with self._connect() as db:
            cur=db.execute("UPDATE agent_approvals SET state='rejected',updated_at=? WHERE approval_id=? AND owner_digest=? AND state='awaiting_approval'",(time.time(),approval_id,self._owner(owner)))
        return cur.rowcount==1

    def mark_submitted(self, approval_id: str, job_id: str):
        with self._connect() as db:
            db.execute("UPDATE agent_approvals SET state='submitted',job_id=?,updated_at=? WHERE approval_id=? AND state='approved'",(job_id,time.time(),approval_id))

    def mark_failed(self, approval_id: str):
        with self._connect() as db:
            db.execute("UPDATE agent_approvals SET state='failed',updated_at=? WHERE approval_id=? AND state='approved'",(time.time(),approval_id))

    @staticmethod
    def _public(row):
        return {"approval_id":row["approval_id"],"goal":row["goal"],"state":row["state"],
                "created_at":int(row["created_at"]),"updated_at":int(row["updated_at"]),
                "expires_at":int(row["expires_at"]),"job_id":row["job_id"]}
