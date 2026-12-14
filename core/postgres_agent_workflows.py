"""Durable multi-step agent workflow execution on the shared PostgreSQL journal.

Only explicitly allowlisted, bounded internal MCP tools are executable here.
No shell, arbitrary Python, external account mutations, or paid inference.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

from core.postgres_agents import PostgresAgentStore


class PostgresWorkflowAgentStore(PostgresAgentStore):
    """Adds a leased step queue and human checkpoints to the approval store."""

    def create_workflow(self, owner: str, goal: str, steps: list[dict[str, Any]]):
        if not 1 <= len(steps) <= 12:
            raise ValueError("Agent workflows require between 1 and 12 steps.")
        return self.create(owner, goal, {"agent_workflow": steps})

    def get(self, owner: str, approval_id: str):
        record = super().get(owner, approval_id)
        if record is None:
            return None
        with self._connect() as db:
            rows = db.execute("""SELECT ordinal,action,state,requires_approval,input_json,
                output_json,attempts,max_attempts,error,created_at,updated_at
                FROM aurora_agent_steps WHERE task_id=%s ORDER BY ordinal""",
                (approval_id,)).fetchall()
        record["steps"] = [dict(row) for row in rows]
        with self._connect() as db:
            events = db.execute("""SELECT event_type,payload_json,created_at FROM aurora_agent_events
                WHERE task_id=%s ORDER BY created_at""", (approval_id,)).fetchall()
        record["events"] = [dict(event) for event in events]
        return record

    def start_workflow(self, task_id: str, steps: list[dict[str, Any]]):
        if not 1 <= len(steps) <= 12:
            raise ValueError("Agent workflows require between 1 and 12 steps.")
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_tasks SET state='queued',updated_at=%s
                WHERE task_id=%s AND state='approved' RETURNING task_id""",
                (now, task_id)).fetchone()
            if not row:
                return None
            for ordinal, step in enumerate(steps, 1):
                needs_approval = bool(step.get("requires_approval", False))
                state = ("waiting_approval" if needs_approval else "queued") if ordinal == 1 else "pending"
                db.execute("""INSERT INTO aurora_agent_steps
                    (step_id,task_id,ordinal,action,state,input_json,idempotency_key,requires_approval,
                     attempts,max_attempts,created_at,updated_at)
                    VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s,%s,0,1,%s,%s)""",
                    (uuid.uuid4().hex, task_id, ordinal, step["action"], state,
                     json.dumps(step.get("input", {}), ensure_ascii=False),
                     f"agent-step:{task_id}:{ordinal}", needs_approval, now, now))
            first = db.execute("SELECT state FROM aurora_agent_steps WHERE task_id=%s AND ordinal=1",
                               (task_id,)).fetchone()
            task_state = "waiting_approval" if first["state"] == "waiting_approval" else "queued"
            db.execute("UPDATE aurora_agent_tasks SET state=%s,updated_at=%s WHERE task_id=%s",
                       (task_state, now, task_id))
            self._event(db, task_id, "task."+task_state, {"step_count": len(steps)})
        return self.get_by_id(task_id)

    def get_by_id(self, task_id: str):
        with self._connect() as db:
            row = db.execute("SELECT * FROM aurora_agent_tasks WHERE task_id=%s", (task_id,)).fetchone()
            if not row:
                return None
            result = self._public(row)
            payload = row["request_json"]
            result["request"] = payload if isinstance(payload, dict) else json.loads(payload)
            rows = db.execute("""SELECT ordinal,action,state,requires_approval,input_json,
                output_json,attempts,max_attempts,error,created_at,updated_at
                FROM aurora_agent_steps WHERE task_id=%s ORDER BY ordinal""", (task_id,)).fetchall()
            result["steps"] = [dict(item) for item in rows]
            return result

    def approve_workflow_step(self, owner: str, task_id: str, ordinal: int) -> bool:
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_steps s SET state='queued',updated_at=%s
                FROM aurora_agent_tasks t WHERE s.task_id=t.task_id AND s.task_id=%s
                AND s.ordinal=%s AND t.owner_digest=%s AND t.state='waiting_approval'
                AND s.state='waiting_approval' RETURNING s.step_id""",
                (now, task_id, ordinal, self._owner(owner))).fetchone()
            if not row:
                return False
            db.execute("UPDATE aurora_agent_tasks SET state='queued',updated_at=%s WHERE task_id=%s",
                       (now, task_id))
            self._event(db, task_id, "step.approved", {"ordinal": ordinal})
        return True

    def reject_workflow_step(self, owner: str, task_id: str, ordinal: int) -> bool:
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_tasks SET state='rejected',updated_at=%s
                WHERE task_id=%s AND owner_digest=%s AND state='waiting_approval'
                AND EXISTS (SELECT 1 FROM aurora_agent_steps s WHERE s.task_id=aurora_agent_tasks.task_id
                    AND s.ordinal=%s AND s.state='waiting_approval') RETURNING task_id""",
                (now, task_id, self._owner(owner), ordinal)).fetchone()
            if not row:
                return False
            db.execute("""UPDATE aurora_agent_steps SET state='cancelled',updated_at=%s
                WHERE task_id=%s AND state IN ('pending','queued','waiting_approval')""",
                (now, task_id))
            self._event(db, task_id, "step.rejected", {"ordinal": ordinal})
        return True

    def claim_next_step(self, worker_id: str, lease_seconds: int = 120):
        now, token = time.time(), uuid.uuid4().hex
        with self._connect() as db:
            row = db.execute("""SELECT s.step_id,s.task_id,s.ordinal,s.action,s.input_json
                FROM aurora_agent_steps s JOIN aurora_agent_tasks t ON t.task_id=s.task_id
                WHERE s.state='queued' AND t.state='queued' AND t.expires_at>%s
                AND NOT EXISTS (SELECT 1 FROM aurora_agent_steps p
                    WHERE p.task_id=s.task_id AND p.ordinal<s.ordinal AND p.state<>'completed')
                ORDER BY t.created_at,s.ordinal LIMIT 1 FOR UPDATE OF t,s SKIP LOCKED""",
                (now,)).fetchone()
            if not row:
                return None
            until = now + max(30, int(lease_seconds))
            claimed = db.execute("""UPDATE aurora_agent_steps SET state='running',attempts=attempts+1,
                lease_token=%s,lease_owner=%s,lease_expires_at=%s,updated_at=%s
                WHERE step_id=%s AND state='queued' RETURNING step_id""",
                (token, str(worker_id)[:120], until, now, row["step_id"])).fetchone()
            if not claimed:
                return None
            db.execute("UPDATE aurora_agent_tasks SET state='running',updated_at=%s WHERE task_id=%s",
                       (now, row["task_id"]))
            prior = db.execute("""SELECT ordinal,output_json FROM aurora_agent_steps
                WHERE task_id=%s AND ordinal<%s AND state='completed' ORDER BY ordinal""",
                (row["task_id"], row["ordinal"])).fetchall()
        data = row["input_json"]
        if not isinstance(data, dict):
            data = json.loads(data)
        context = {}
        for item in prior:
            value = item["output_json"]
            context[str(item["ordinal"])] = value
        return {"step_id":row["step_id"],"task_id":row["task_id"],"ordinal":row["ordinal"],
                "action":row["action"],"input":data,"context":context,"lease_token":token,
                "worker_id":str(worker_id)[:120]}

    def heartbeat_step(self, step_id: str, lease_token: str, lease_seconds: int = 120) -> bool:
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_steps SET lease_expires_at=%s,updated_at=%s
                WHERE step_id=%s AND state='running' AND lease_token=%s
                AND lease_expires_at>%s RETURNING step_id""",
                (now+max(30,int(lease_seconds)), now, step_id, lease_token, now)).fetchone()
        return row is not None

    def complete_step(self, step_id: str, lease_token: str, output: Any) -> bool:
        encoded = json.dumps(output, ensure_ascii=False, default=str)
        if len(encoded.encode("utf-8")) > 100_000:
            raise ValueError("Agent step output exceeds the 100 KB limit.")
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_steps SET state='completed',output_json=%s::jsonb,
                lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL,updated_at=%s,error=NULL
                WHERE step_id=%s AND state='running' AND lease_token=%s
                AND lease_expires_at>%s RETURNING task_id,ordinal""",
                (encoded, now, step_id, lease_token, now)).fetchone()
            if not row:
                return False
            nxt = db.execute("""SELECT ordinal,requires_approval FROM aurora_agent_steps
                WHERE task_id=%s AND ordinal>%s ORDER BY ordinal LIMIT 1""",
                (row["task_id"], row["ordinal"])).fetchone()
            if not nxt:
                task_state = "completed"
            elif nxt["requires_approval"]:
                task_state = "waiting_approval"
                db.execute("""UPDATE aurora_agent_steps SET state='waiting_approval',updated_at=%s
                    WHERE task_id=%s AND ordinal=%s AND state='pending'""",
                    (now, row["task_id"], nxt["ordinal"]))
            else:
                task_state = "queued"
                db.execute("""UPDATE aurora_agent_steps SET state='queued',updated_at=%s
                    WHERE task_id=%s AND ordinal=%s AND state='pending'""",
                    (now, row["task_id"], nxt["ordinal"]))
            db.execute("UPDATE aurora_agent_tasks SET state=%s,updated_at=%s WHERE task_id=%s",
                       (task_state, now, row["task_id"]))
            self._event(db, row["task_id"], "step.completed",
                        {"ordinal":row["ordinal"],"next_state":task_state})
        return True

    def fail_step(self, step_id: str, lease_token: str, error: str) -> bool:
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_steps SET state='failed',error=%s,updated_at=%s,
                lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL
                WHERE step_id=%s AND state='running' AND lease_token=%s
                AND lease_expires_at>%s RETURNING task_id,ordinal""",
                (str(error)[:500], now, step_id, lease_token, now)).fetchone()
            if not row:
                return False
            db.execute("UPDATE aurora_agent_tasks SET state='failed',error=%s,updated_at=%s WHERE task_id=%s",
                       (str(error)[:500], now, row["task_id"]))
            db.execute("""UPDATE aurora_agent_steps SET state='cancelled',updated_at=%s
                WHERE task_id=%s AND state IN ('pending','queued','waiting_approval')""",
                (now, row["task_id"]))
            self._event(db, row["task_id"], "step.failed", {"ordinal":row["ordinal"]})
        return True

    def recover_expired_agent_steps(self) -> int:
        now = time.time()
        with self._connect() as db:
            rows = db.execute("""UPDATE aurora_agent_steps SET state='failed',
                error='Agent step lease expired; automatic replay is disabled.',updated_at=%s,
                lease_token=NULL,lease_owner=NULL,lease_expires_at=NULL
                WHERE state='running' AND lease_expires_at<=%s RETURNING task_id,ordinal""",
                (now, now)).fetchall()
            for row in rows:
                db.execute("""UPDATE aurora_agent_tasks SET state='failed',
                    error='An agent step lease expired; review the task before resubmitting.',updated_at=%s
                    WHERE task_id=%s AND state='running'""", (now, row["task_id"]))
                db.execute("""UPDATE aurora_agent_steps SET state='cancelled',updated_at=%s
                    WHERE task_id=%s AND state IN ('pending','queued','waiting_approval')""",
                    (now, row["task_id"]))
                self._event(db, row["task_id"], "step.lease_expired", {"ordinal":row["ordinal"]})
        return len(rows)

    def cancel_workflow(self, owner: str, task_id: str) -> bool:
        now = time.time()
        with self._connect() as db:
            row = db.execute("""UPDATE aurora_agent_tasks SET state='cancelled',updated_at=%s
                WHERE task_id=%s AND owner_digest=%s AND state IN ('awaiting_approval','queued','waiting_approval')
                RETURNING task_id""", (now, task_id, self._owner(owner))).fetchone()
            if not row:
                return False
            db.execute("""UPDATE aurora_agent_steps SET state='cancelled',updated_at=%s
                WHERE task_id=%s AND state IN ('pending','queued','waiting_approval')""",
                (now, task_id))
            self._event(db, task_id, "task.cancelled", {})
        return True
