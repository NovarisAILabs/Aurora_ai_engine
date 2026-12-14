"""PostgreSQL-backed webhook subscriptions and transactional delivery outbox."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import sqlite3
import time
import uuid
from urllib.parse import urlsplit


class PostgresWebhookStore:
    MAX_SUBSCRIPTIONS = 10
    MAX_ATTEMPTS = 8

    def __init__(self, database_url: str, allowed_hosts=None, connect_timeout: int = 10):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("PostgreSQL webhooks require psycopg 3.") from exc
        self._psycopg, self._dict_row = psycopg, dict_row
        self.database_url = database_url
        self.connect_timeout = max(2, min(30, int(connect_timeout)))
        self.allowed_hosts = {h.strip().lower().rstrip(".") for h in (allowed_hosts or set()) if h.strip()}
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS webhook_subscriptions(
                subscription_id TEXT PRIMARY KEY, owner_digest TEXT NOT NULL, target_url TEXT NOT NULL,
                signing_secret TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
                active BOOLEAN NOT NULL DEFAULT TRUE)""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_webhook_owner ON webhook_subscriptions(owner_digest,created_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS webhook_outbox(
                delivery_id TEXT PRIMARY KEY, subscription_id TEXT NOT NULL REFERENCES webhook_subscriptions(subscription_id),
                event_key TEXT NOT NULL, event_type TEXT NOT NULL, payload_json JSONB NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at DOUBLE PRECISION NOT NULL, created_at DOUBLE PRECISION NOT NULL,
                updated_at DOUBLE PRECISION NOT NULL, last_status INTEGER, last_error TEXT,
                UNIQUE(subscription_id,event_key))""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_webhook_due ON webhook_outbox(state,next_attempt_at)")

    def _connect(self):
        return self._psycopg.connect(self.database_url, connect_timeout=self.connect_timeout, row_factory=self._dict_row)

    @staticmethod
    def owner_digest(owner):
        return hashlib.sha256(str(owner).encode()).hexdigest()

    def validate_url(self, url: str) -> str:
        if len(url) > 2048:
            raise ValueError("Webhook URL is too long.")
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Webhook URL must contain a valid hostname and port.") from exc
        if parsed.scheme != "https" or not host or parsed.username or parsed.password:
            raise ValueError("Webhook URL must use HTTPS without embedded credentials.")
        if port not in (None, 443) or parsed.query or parsed.fragment:
            raise ValueError("Webhook URL may use only HTTPS port 443 and no query or fragment.")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("Webhook URL host must be an operator-allowlisted DNS hostname.")
        if host not in self.allowed_hosts:
            raise ValueError("Webhook hostname is not in AURORA_WEBHOOK_ALLOWED_HOSTS.")
        return url

    def create_subscription(self, owner, url):
        url = self.validate_url(url)
        digest, now, sid = self.owner_digest(owner), time.time(), uuid.uuid4().hex
        secret = secrets.token_urlsafe(32)
        with self._connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (digest,))
            count = db.execute("SELECT COUNT(*) AS n FROM webhook_subscriptions WHERE owner_digest=%s AND active=TRUE", (digest,)).fetchone()["n"]
            if int(count) >= self.MAX_SUBSCRIPTIONS:
                raise OverflowError("This tenant has reached the active webhook subscription limit.")
            db.execute("INSERT INTO webhook_subscriptions VALUES(%s,%s,%s,%s,%s,TRUE)", (sid,digest,url,secret,now))
        return {"subscription_id":sid,"url":url,"created_at":int(now),"signing_secret":secret,
                "warning":"Save this signing secret now; it is shown only once."}

    def list_subscriptions(self, owner):
        with self._connect() as db:
            rows = db.execute("SELECT subscription_id,target_url,created_at,active FROM webhook_subscriptions WHERE owner_digest=%s ORDER BY created_at DESC",
                              (self.owner_digest(owner),)).fetchall()
        return [{"subscription_id":r["subscription_id"],"url":r["target_url"],"created_at":int(r["created_at"]),"active":bool(r["active"])} for r in rows]

    def delete_subscription(self, owner, sid):
        with self._connect() as db:
            row = db.execute("UPDATE webhook_subscriptions SET active=FALSE WHERE subscription_id=%s AND owner_digest=%s AND active=TRUE RETURNING subscription_id",
                             (sid,self.owner_digest(owner))).fetchone()
            if row:
                db.execute("""UPDATE webhook_outbox SET state='dead',last_error='Webhook subscription was disabled.',updated_at=%s
                              WHERE subscription_id=%s AND state IN ('queued','retry')""",(time.time(),sid))
        return row is not None

    def migrate_from(self, source_path):
        """Idempotently copy webhook state from a legacy SQLite database."""
        source = str(source_path)
        if not source:
            return {"subscriptions": 0, "deliveries": 0}
        try:
            legacy = sqlite3.connect(source)
            legacy.row_factory = sqlite3.Row
            tables = {r["name"] for r in legacy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"webhook_subscriptions", "webhook_outbox"}.issubset(tables):
                legacy.close()
                return {"subscriptions": 0, "deliveries": 0}
            subscriptions = legacy.execute("SELECT * FROM webhook_subscriptions").fetchall()
            deliveries = legacy.execute("SELECT * FROM webhook_outbox").fetchall()
        except sqlite3.Error:
            return {"subscriptions": 0, "deliveries": 0}
        finally:
            try:
                legacy.close()
            except Exception:
                pass
        with self._connect() as db:
            for row in subscriptions:
                db.execute("""INSERT INTO webhook_subscriptions
                    (subscription_id,owner_digest,target_url,signing_secret,created_at,active)
                    VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(subscription_id) DO NOTHING""",
                    (row["subscription_id"],row["owner_digest"],row["target_url"],row["signing_secret"],
                     row["created_at"],bool(row["active"])))
            for row in deliveries:
                db.execute("""INSERT INTO webhook_outbox
                    (delivery_id,subscription_id,event_key,event_type,payload_json,state,attempts,
                     next_attempt_at,created_at,updated_at,last_status,last_error)
                    VALUES(%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(delivery_id) DO NOTHING""",
                    (row["delivery_id"],row["subscription_id"],row["event_key"],row["event_type"],
                     row["payload_json"],row["state"],row["attempts"],row["next_attempt_at"],
                     row["created_at"],row["updated_at"],row["last_status"],row["last_error"]))
        return {"subscriptions": len(subscriptions), "deliveries": len(deliveries)}

    def enqueue(self, owner_digest, event_key, event_type, data):
        now = time.time()
        payload = {"id":uuid.uuid4().hex,"type":event_type,"created_at":int(now),"data":data}
        with self._connect() as db:
            rows = db.execute("SELECT subscription_id FROM webhook_subscriptions WHERE owner_digest=%s AND active=TRUE",
                              (owner_digest,)).fetchall()
            for sub in rows:
                db.execute("""INSERT INTO webhook_outbox
                    (delivery_id,subscription_id,event_key,event_type,payload_json,state,attempts,next_attempt_at,created_at,updated_at)
                    VALUES(%s,%s,%s,%s,%s::jsonb,'queued',0,%s,%s,%s) ON CONFLICT(subscription_id,event_key) DO NOTHING""",
                    (uuid.uuid4().hex,sub["subscription_id"],event_key,event_type,json.dumps(payload),now,now,now))
        return len(rows)

    def claim_due(self):
        now = time.time()
        with self._connect() as db:
            db.execute("""UPDATE webhook_outbox SET state='retry',next_attempt_at=%s,updated_at=%s
                          WHERE state='sending' AND updated_at<%s""",(now,now,now-90))
            row = db.execute("""SELECT o.*,s.target_url,s.signing_secret FROM webhook_outbox o
                JOIN webhook_subscriptions s ON s.subscription_id=o.subscription_id
                WHERE s.active=TRUE AND o.state IN ('queued','retry') AND o.next_attempt_at<=%s
                ORDER BY o.created_at LIMIT 1 FOR UPDATE OF o SKIP LOCKED""",(now,)).fetchone()
            if not row:
                return None
            updated = db.execute("""UPDATE webhook_outbox SET state='sending',attempts=attempts+1,updated_at=%s
                                    WHERE delivery_id=%s AND state IN ('queued','retry') RETURNING delivery_id""",
                                 (now,row["delivery_id"])).fetchone()
            if not updated:
                return None
            item = dict(row)
            item["attempts"] = int(row["attempts"]) + 1
            item["payload"] = row["payload_json"] if isinstance(row["payload_json"],dict) else json.loads(row["payload_json"])
            return item

    def mark_delivered(self, delivery_id, status):
        with self._connect() as db:
            row=db.execute("""UPDATE webhook_outbox SET state='delivered',last_status=%s,last_error=NULL,updated_at=%s
                              WHERE delivery_id=%s AND state='sending' RETURNING delivery_id""",
                           (status,time.time(),delivery_id)).fetchone()
        return row is not None

    def mark_failed(self, delivery_id, attempts, error, status=None):
        now=time.time(); terminal=int(attempts)>=self.MAX_ATTEMPTS; delay=min(300,2**min(int(attempts),8))
        with self._connect() as db:
            row=db.execute("""UPDATE webhook_outbox SET state=%s,next_attempt_at=%s,last_status=%s,last_error=%s,updated_at=%s
                              WHERE delivery_id=%s AND state='sending' RETURNING delivery_id""",
                           ("dead" if terminal else "retry",now+delay,status,str(error)[:240],now,delivery_id)).fetchone()
        return row is not None

    def list_deliveries(self, owner, limit=50):
        with self._connect() as db:
            rows=db.execute("""SELECT o.delivery_id,o.subscription_id,o.event_type,o.state,o.attempts,
                o.next_attempt_at,o.created_at,o.updated_at,o.last_status,o.last_error
                FROM webhook_outbox o JOIN webhook_subscriptions s ON s.subscription_id=o.subscription_id
                WHERE s.owner_digest=%s ORDER BY o.created_at DESC LIMIT %s""",
                (self.owner_digest(owner),max(1,min(100,int(limit))))).fetchall()
        return [dict(r) for r in rows]

    def retry_dead(self, owner, delivery_id):
        now=time.time()
        with self._connect() as db:
            row=db.execute("""UPDATE webhook_outbox SET state='queued',attempts=0,next_attempt_at=%s,
                last_status=NULL,last_error=NULL,updated_at=%s WHERE delivery_id=%s AND state='dead'
                AND subscription_id IN (SELECT subscription_id FROM webhook_subscriptions
                    WHERE owner_digest=%s AND active=TRUE) RETURNING delivery_id""",
                (now,now,delivery_id,self.owner_digest(owner))).fetchone()
        return row is not None

    def outbox_counts(self):
        with self._connect() as db:
            rows=db.execute("SELECT state,COUNT(*) AS n FROM webhook_outbox GROUP BY state").fetchall()
        return {r["state"]:int(r["n"]) for r in rows}
