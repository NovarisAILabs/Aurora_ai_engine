"""Durable, tenant-scoped HTTPS webhook outbox with signed deliveries and bounded retries."""
from __future__ import annotations
import hashlib,hmac,ipaddress,json,secrets,sqlite3,time,uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPError,HTTPRedirectHandler,Request,URLError,build_opener

class WebhookStore:
    MAX_SUBSCRIPTIONS=10
    MAX_ATTEMPTS=8
    def __init__(self,database_path,allowed_hosts=None):
        self.database_path=Path(database_path); self.database_path.parent.mkdir(parents=True,exist_ok=True)
        self.allowed_hosts={h.strip().lower().rstrip(".") for h in (allowed_hosts or set()) if h.strip()}
        try:self.database_path.parent.chmod(0o700)
        except OSError:pass
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS webhook_subscriptions(
                subscription_id TEXT PRIMARY KEY,owner_digest TEXT NOT NULL,target_url TEXT NOT NULL,
                signing_secret TEXT NOT NULL,created_at REAL NOT NULL,active INTEGER NOT NULL DEFAULT 1)""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_webhook_owner ON webhook_subscriptions(owner_digest,created_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS webhook_outbox(
                delivery_id TEXT PRIMARY KEY,subscription_id TEXT NOT NULL,event_key TEXT NOT NULL,
                event_type TEXT NOT NULL,payload_json TEXT NOT NULL,state TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,next_attempt_at REAL NOT NULL,created_at REAL NOT NULL,
                updated_at REAL NOT NULL,last_status INTEGER,last_error TEXT,
                UNIQUE(subscription_id,event_key),
                FOREIGN KEY(subscription_id) REFERENCES webhook_subscriptions(subscription_id))""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_webhook_due ON webhook_outbox(state,next_attempt_at)")
        try:self.database_path.chmod(0o600)
        except OSError:pass
    @contextmanager
    def _connect(self):
        db=sqlite3.connect(str(self.database_path),timeout=10);db.row_factory=sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        try:yield db;db.commit()
        except Exception:db.rollback();raise
        finally:db.close()
    @staticmethod
    def owner_digest(owner):return hashlib.sha256(str(owner).encode()).hexdigest()
    def validate_url(self,url):
        if len(url)>2048:raise ValueError("Webhook URL is too long.")
        try:
            p=urlsplit(url);host=(p.hostname or "").lower().rstrip(".");port=p.port
        except ValueError as exc:raise ValueError("Webhook URL must contain a valid hostname and port.") from exc
        try:ipaddress.ip_address(host)
        except ValueError:pass
        else:raise ValueError("Webhook URL host must be an operator-allowlisted DNS hostname.")
        if p.scheme!="https" or not host or p.username or p.password:raise ValueError("Webhook URL must use HTTPS without embedded credentials.")
        if port not in (None,443) or p.query or p.fragment:raise ValueError("Webhook URL may use only HTTPS port 443 and no query or fragment.")
        if host not in self.allowed_hosts:raise ValueError("Webhook hostname is not in AURORA_WEBHOOK_ALLOWED_HOSTS.")
        return url
    def create_subscription(self,owner,url):
        url=self.validate_url(url);digest=self.owner_digest(owner);secret=secrets.token_urlsafe(32);sid=uuid.uuid4().hex;now=time.time()
        with self._connect() as db:
            n=db.execute("SELECT COUNT(*) n FROM webhook_subscriptions WHERE owner_digest=? AND active=1",(digest,)).fetchone()["n"]
            if n>=self.MAX_SUBSCRIPTIONS:raise OverflowError("This tenant has reached the active webhook subscription limit.")
            db.execute("INSERT INTO webhook_subscriptions VALUES(?,?,?,?,?,1)",(sid,digest,url,secret,now))
        return {"subscription_id":sid,"url":url,"created_at":int(now),"signing_secret":secret,"warning":"Save this signing secret now; it is shown only once."}
    def list_subscriptions(self,owner):
        with self._connect() as db:rows=db.execute("SELECT subscription_id,target_url,created_at,active FROM webhook_subscriptions WHERE owner_digest=? ORDER BY created_at DESC",(self.owner_digest(owner),)).fetchall()
        return [{"subscription_id":r["subscription_id"],"url":r["target_url"],"created_at":int(r["created_at"]),"active":bool(r["active"])} for r in rows]
    def delete_subscription(self,owner,sid):
        with self._connect() as db:
            cur=db.execute("UPDATE webhook_subscriptions SET active=0 WHERE subscription_id=? AND owner_digest=? AND active=1",(sid,self.owner_digest(owner)))
            if cur.rowcount == 1:
                db.execute("""UPDATE webhook_outbox SET state='dead',last_error='Webhook subscription was disabled.',updated_at=?
                    WHERE subscription_id=? AND state IN ('queued','retry')""",(time.time(),sid))
        return cur.rowcount==1

    def migrate_from(self, source_path):
        """Idempotently migrate the prior standalone webhook database into the shared job DB."""
        source = Path(source_path)
        if not source.exists() or source.resolve() == self.database_path.resolve():
            return {"subscriptions": 0, "deliveries": 0}
        with self._connect() as db:
            db.execute("ATTACH DATABASE ? AS legacy_webhooks", (str(source.resolve()),))
            tables = {row["name"] for row in db.execute(
                "SELECT name FROM legacy_webhooks.sqlite_master WHERE type='table'"
            ).fetchall()}
            if "webhook_subscriptions" not in tables or "webhook_outbox" not in tables:
                return {"subscriptions": 0, "deliveries": 0}
            subscriptions = db.execute(
                """INSERT OR IGNORE INTO main.webhook_subscriptions
                   (subscription_id,owner_digest,target_url,signing_secret,created_at,active)
                   SELECT subscription_id,owner_digest,target_url,signing_secret,created_at,active
                   FROM legacy_webhooks.webhook_subscriptions"""
            ).rowcount
            deliveries = db.execute(
                """INSERT OR IGNORE INTO main.webhook_outbox
                   (delivery_id,subscription_id,event_key,event_type,payload_json,state,attempts,
                    next_attempt_at,created_at,updated_at,last_status,last_error)
                   SELECT delivery_id,subscription_id,event_key,event_type,payload_json,state,attempts,
                    next_attempt_at,created_at,updated_at,last_status,last_error
                   FROM legacy_webhooks.webhook_outbox"""
            ).rowcount
        return {"subscriptions": max(0, subscriptions), "deliveries": max(0, deliveries)}

    def enqueue(self,owner_digest,event_key,event_type,data):
        now=time.time();payload={"id":uuid.uuid4().hex,"type":event_type,"created_at":int(now),"data":data}
        with self._connect() as db:
            subs=db.execute("SELECT subscription_id FROM webhook_subscriptions WHERE owner_digest=? AND active=1",(owner_digest,)).fetchall()
            for sub in subs:
                db.execute("""INSERT OR IGNORE INTO webhook_outbox
                    (delivery_id,subscription_id,event_key,event_type,payload_json,state,attempts,next_attempt_at,created_at,updated_at)
                    VALUES(?,?,?,?,?,'queued',0,?,?,?)""",
                    (uuid.uuid4().hex,sub["subscription_id"],event_key,event_type,json.dumps(payload,ensure_ascii=False),now,now,now))
        return len(subs)
    def claim_due(self):
        now=time.time()
        with self._connect() as db:
            db.execute("UPDATE webhook_outbox SET state='retry',next_attempt_at=?,updated_at=? WHERE state='sending' AND updated_at<?",(now,now,now-90))
            row=db.execute("""SELECT o.*,s.target_url,s.signing_secret FROM webhook_outbox o JOIN webhook_subscriptions s
                ON s.subscription_id=o.subscription_id WHERE s.active=1 AND o.state IN ('queued','retry')
                AND o.next_attempt_at<=? ORDER BY o.created_at LIMIT 1""",(now,)).fetchone()
            if not row:return None
            cur=db.execute("UPDATE webhook_outbox SET state='sending',attempts=attempts+1,updated_at=? WHERE delivery_id=? AND state IN ('queued','retry')",(now,row["delivery_id"]))
            if cur.rowcount!=1:return None
            out=dict(row);out["attempts"]=int(row["attempts"])+1;out["payload"]=json.loads(row["payload_json"]);return out
    def mark_delivered(self,did,status):
        with self._connect() as db:db.execute("UPDATE webhook_outbox SET state='delivered',last_status=?,last_error=NULL,updated_at=? WHERE delivery_id=? AND state='sending'",(status,time.time(),did))
    def mark_failed(self,did,attempts,error,status=None):
        now=time.time();terminal=attempts>=self.MAX_ATTEMPTS;delay=min(300,2**min(attempts,8))
        with self._connect() as db:db.execute("UPDATE webhook_outbox SET state=?,next_attempt_at=?,last_status=?,last_error=?,updated_at=? WHERE delivery_id=? AND state='sending'",("dead" if terminal else "retry",now+delay,status,error[:240],now,did))

    def list_deliveries(self,owner,limit=50):
        with self._connect() as db:
            rows=db.execute("""SELECT o.delivery_id,o.subscription_id,o.event_type,o.state,o.attempts,
                o.next_attempt_at,o.created_at,o.updated_at,o.last_status,o.last_error
                FROM webhook_outbox o JOIN webhook_subscriptions s ON s.subscription_id=o.subscription_id
                WHERE s.owner_digest=? ORDER BY o.created_at DESC LIMIT ?""",
                (self.owner_digest(owner),max(1,min(100,int(limit))))).fetchall()
        return [dict(row) for row in rows]

    def retry_dead(self,owner,delivery_id):
        now=time.time()
        with self._connect() as db:
            cur=db.execute("""UPDATE webhook_outbox SET state='queued',attempts=0,next_attempt_at=?,
                last_status=NULL,last_error=NULL,updated_at=? WHERE delivery_id=? AND state='dead'
                AND subscription_id IN (SELECT subscription_id FROM webhook_subscriptions
                    WHERE owner_digest=? AND active=1)""",
                (now,now,delivery_id,self.owner_digest(owner)))
        return cur.rowcount==1

    def outbox_counts(self):
        with self._connect() as db:rows=db.execute("SELECT state,COUNT(*) n FROM webhook_outbox GROUP BY state").fetchall()
        return {r["state"]:int(r["n"]) for r in rows}

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):return None

def deliver_one(store,timeout_seconds=8.0):
    item=store.claim_due()
    if item is None:return False
    body=json.dumps(item["payload"],ensure_ascii=False,separators=(",",":")).encode()
    timestamp=str(int(time.time()));sig=hmac.new(item["signing_secret"].encode(),timestamp.encode()+b"."+body,hashlib.sha256).hexdigest()
    req=Request(item["target_url"],data=body,method="POST",headers={
        "Content-Type":"application/json","User-Agent":"AURORA-Webhooks/2.0",
        "X-Aurora-Delivery":item["delivery_id"],"X-Aurora-Event":item["event_type"],
        "X-Aurora-Timestamp":timestamp,"X-Aurora-Signature":"sha256="+sig})
    try:
        with build_opener(_NoRedirect).open(req,timeout=timeout_seconds) as response:
            status=int(response.status);response.read(1024)
        if 200<=status<300:store.mark_delivered(item["delivery_id"],status)
        else:store.mark_failed(item["delivery_id"],item["attempts"],"HTTP "+str(status),status)
    except HTTPError as exc:store.mark_failed(item["delivery_id"],item["attempts"],"HTTP "+str(exc.code),int(exc.code))
    except (URLError,TimeoutError,OSError,ValueError) as exc:store.mark_failed(item["delivery_id"],item["attempts"],type(exc).__name__)
    return True
