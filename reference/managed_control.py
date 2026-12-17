"""PostgreSQL resource intent store. No external calls inside PG transactions."""
import re
import uuid
from dataclasses import dataclass
from contextlib import closing

from persistent_runtime import LostLease
from pg_store import open_db
from sandbox_pool import LeaseLost

HEX32=re.compile(r"[a-f0-9]{32}")

DDL=("""CREATE TABLE IF NOT EXISTS sandbox_config(id integer PRIMARY KEY CHECK(id=1),
    identity text NOT NULL, capacity integer NOT NULL CHECK(capacity BETWEEN 1 AND 32))""",
    """CREATE TABLE IF NOT EXISTS sandbox_resources(resource_id text PRIMARY KEY,
    run_id text NOT NULL UNIQUE REFERENCES runs(id), identity text UNIQUE,
    state text NOT NULL CHECK(state IN ('provisioning','ready','draining','destroyed')),
    claim_worker text, claim_epoch bigint NOT NULL DEFAULT 0, claim_expiry timestamptz,
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(), last_error text,
    CHECK((claim_worker IS NULL)=(claim_expiry IS NULL)),
    CHECK((state='provisioning')=(identity IS NULL)))""",
    """CREATE INDEX IF NOT EXISTS sandbox_due ON sandbox_resources(available_at,resource_id)
        WHERE state IN ('provisioning','draining')""")


def initialize_control(dsn,schema,identity,capacity):
    if not isinstance(identity,str) or not HEX32.fullmatch(identity) or type(capacity) is not int or not 1<=capacity<=32:
        raise ValueError("invalid pool configuration")
    with closing(open_db(dsn,schema)) as db,db.transaction():
        for statement in DDL: db.execute(statement)
        db.execute("INSERT INTO sandbox_config VALUES(1,%s,%s) ON CONFLICT DO NOTHING",(identity,capacity))
        if db.execute("SELECT identity,capacity FROM sandbox_config WHERE id=1").fetchone()!=(identity,capacity):
            raise ValueError("pool identity or capacity mismatch")


@dataclass(frozen=True)
class Intent:
    resource_id:str
    run_id:str
    worker:str
    epoch:int
    action:str
    identity:str|None


def reserve(db,run_id):
    """Caller holds Run row lock. Serialize capacity decisions only."""
    row=db.execute("SELECT resource_id,state,identity FROM sandbox_resources WHERE run_id=%s",(run_id,)).fetchone()
    if row: return row
    capacity=db.execute("SELECT capacity FROM sandbox_config WHERE id=1 FOR UPDATE").fetchone()[0]
    if db.execute("SELECT count(*) FROM sandbox_resources WHERE state!='destroyed'").fetchone()[0]>=capacity:
        return None
    rid=uuid.uuid4().hex
    db.execute("INSERT INTO sandbox_resources(resource_id,run_id,state) VALUES(%s,%s,'provisioning')",(rid,run_id))
    return rid,"provisioning",None


class ControlStore:
    def __init__(self,dsn,schema,identity):
        self.db=open_db(dsn,schema)
        try:
            row=self.db.execute("SELECT identity,capacity FROM sandbox_config WHERE id=1").fetchone()
            if not row or row[0]!=identity: raise ValueError("pool identity mismatch")
            self.identity=identity
        except BaseException: self.db.close();raise

    def close(self): self.db.close()

    def claim(self,worker,ttl=30):
        if not worker or not 0<ttl<=3600: raise ValueError("invalid claim")
        with self.db.transaction():
            # Terminal Runs with unknown/active operations are never reclaimed.
            # Do not turn provisioning into draining: require provision receipt first.
            self.db.execute("""UPDATE sandbox_resources s SET state='draining',available_at=clock_timestamp()
                WHERE s.state='ready' AND EXISTS(SELECT 1 FROM runs r WHERE r.id=s.run_id AND r.state IN ('succeeded','failed','canceled'))
                AND NOT EXISTS(SELECT 1 FROM harness_operations o WHERE o.run_id=s.run_id AND o.state IN ('dispatching','running','unknown'))""")
            row=self.db.execute("""SELECT resource_id,run_id,state,identity FROM sandbox_resources
                WHERE state IN ('provisioning','draining') AND available_at<=clock_timestamp()
                AND (claim_worker IS NULL OR claim_expiry<=clock_timestamp())
                ORDER BY available_at,resource_id FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
            if not row: return None
            rid,run,state,identity=row
            epoch=self.db.execute("""UPDATE sandbox_resources SET claim_worker=%s,claim_epoch=claim_epoch+1,
                claim_expiry=clock_timestamp()+%s*interval '1 second' WHERE resource_id=%s RETURNING claim_epoch""",(worker,ttl,rid)).fetchone()[0]
            return Intent(rid,run,worker,epoch,"create" if state=="provisioning" else "destroy",identity)

    def _owned(self,intent):
        row=self.db.execute("""SELECT run_id,state,identity,claim_worker,claim_epoch FROM sandbox_resources
            WHERE resource_id=%s FOR UPDATE""",(intent.resource_id,)).fetchone()
        expected=(intent.run_id,"provisioning" if intent.action=="create" else "draining",intent.identity,intent.worker,intent.epoch)
        if row!=expected or not self.db.execute("SELECT claim_expiry>clock_timestamp() FROM sandbox_resources WHERE resource_id=%s",(intent.resource_id,)).fetchone()[0]:
            raise LostLease(intent)

    def confirm(self,intent,identity):
        with self.db.transaction():
            self._owned(intent)
            if intent.action=="create":
                if not isinstance(identity,str) or not HEX32.fullmatch(identity): raise ValueError("invalid resource receipt")
                state="ready"
            elif intent.action=="destroy" and identity is None:
                state="destroyed";identity=intent.identity
            else: raise ValueError("invalid lifecycle result")
            self.db.execute("""UPDATE sandbox_resources SET state=%s,identity=%s,claim_worker=NULL,claim_expiry=NULL,last_error=NULL
                WHERE resource_id=%s""",(state,identity,intent.resource_id))

    def retry(self,intent,error):
        with self.db.transaction():
            self._owned(intent)
            self.db.execute("""UPDATE sandbox_resources SET claim_worker=NULL,claim_expiry=NULL,last_error=%s,
                available_at=clock_timestamp()+interval '1 second' WHERE resource_id=%s""",(type(error).__name__,intent.resource_id))

    def authorize(self,lease):
        # DB clock and epoch are used at admission; no DB lock while calling provider.
        with self.db.transaction():
            row=self.db.execute("SELECT state,worker,epoch FROM runs WHERE id=%s FOR UPDATE",(lease.run_id,)).fetchone()
            if not row or row[0] not in ("running","cancel_requested") or row[1:]!=(lease.worker,lease.epoch): raise LostLease(lease)
            if not self.db.execute("SELECT expiry>clock_timestamp() FROM runs WHERE id=%s",(lease.run_id,)).fetchone()[0]: raise LostLease(lease)
            resource=self.db.execute("SELECT resource_id,identity FROM sandbox_resources WHERE run_id=%s AND state='ready'",(lease.run_id,)).fetchone()
            if not resource: raise LeaseLost("run has no confirmed sandbox")
            return resource


def reconcile_one(control,driver,worker,ttl=30,after_effect=lambda:None):
    intent=control.claim(worker,ttl)
    if intent is None: return False
    try:
        receipt=driver.lifecycle(intent.resource_id,intent.run_id,intent.epoch,intent.action,intent.identity)
        after_effect()
        control.confirm(intent,receipt)
    except LostLease:
        pass
    except (OSError,ValueError,RuntimeError) as exc:
        try: control.retry(intent,exc)
        except LostLease: pass
    return True
