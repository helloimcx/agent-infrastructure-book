"""Unified, resumable two-turn agent; fixed probe only, not arbitrary shell."""
import hashlib
import json
import uuid
from contextlib import closing
from dataclasses import dataclass, asdict

from psycopg import sql
from psycopg.types.json import Jsonb
from pg_store import PgStore, DDL, open_db
from persistent_runtime import Lease, LostLease
from remote_agent import COMMAND, Observation
from agent_server import TERMINAL

PARKED = "needs_reconciliation"
DIGEST = hashlib.sha256(COMMAND.encode()).hexdigest()

@dataclass(frozen=True)
class Profile:
    mode: str = "scripted"
    base_url: str = ""
    model: str = "scripted-v1"
    credential_ref: str = "none"
    max_calls: int = 2
    token_threshold: int = 10000
    provider_mode: str = "fixture"
    provider_ref: str = "fixture"
    contract: str = "fixed-probe-v1"

    def __post_init__(self):
        if self.mode not in ("scripted","chat") or self.provider_mode not in ("fixture","e2b"):
            raise ValueError("unsupported mode")
        if self.contract!="fixed-probe-v1" or not 2<=self.max_calls<=32 or not 1<=self.token_threshold<=10000000:
            raise ValueError("invalid profile")
        if not self.model or not self.credential_ref or not self.provider_ref:
            raise ValueError("missing profile field")
        if self.mode=="chat":
            from model_adapter import ChatAdapter
            ChatAdapter(self.base_url,"non-secret-placeholder",self.model)
        elif self.base_url or self.model!="scripted-v1":
            raise ValueError("invalid scripted profile")

    def canonical(self):
        return json.dumps(asdict(self),sort_keys=True,separators=(",",":"))

    @property
    def version(self):
        return hashlib.sha256(self.canonical().encode()).hexdigest()

EXTRA = (
    """CREATE TABLE IF NOT EXISTS unified_profile (
       id integer PRIMARY KEY CHECK(id=1), version text NOT NULL, config text NOT NULL,
       provider_identity text NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS checkpoints (
       run_id text PRIMARY KEY REFERENCES runs(id), profile_version text NOT NULL,
       phase text NOT NULL CHECK(phase IN ('first_model','tool','final_model','done')),
       history jsonb NOT NULL, available_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
    """CREATE TABLE IF NOT EXISTS usage_ledger (
       request_id text PRIMARY KEY, run_id text NOT NULL REFERENCES runs(id),
       epoch bigint NOT NULL, state text NOT NULL CHECK(state IN ('pending','known','unknown')),
       profile_version text NOT NULL, prompt_tokens bigint, completion_tokens bigint,
       total_tokens bigint, response_id text, applied boolean NOT NULL DEFAULT false)""",
    """CREATE INDEX IF NOT EXISTS usage_run_idx ON usage_ledger(run_id)""",
    """CREATE TABLE IF NOT EXISTS operation_ledger (
       run_id text PRIMARY KEY REFERENCES runs(id), operation_id text UNIQUE NOT NULL,
       digest text NOT NULL, provider text NOT NULL, state text NOT NULL,
       execution_id text, output text, call_id text NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS fixture_identity (id integer PRIMARY KEY CHECK(id=1), value text NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS fixture_executions (
       operation_id text PRIMARY KEY, digest text NOT NULL, execution_id text NOT NULL,
       state text NOT NULL, ready_at timestamptz NOT NULL, output text NOT NULL DEFAULT '')""",
)

def initialize_unified(dsn,profile,schema="agent_unified"):
    if schema=="agent_demo":
        raise ValueError("use a separate unified schema")
    with closing(open_db(dsn,schema)) as db, db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)",("agent-book:"+schema,))
        db.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        for statement in DDL:
            db.execute(statement.replace("'cancel_requested','succeeded'", "'cancel_requested','waiting_remote','needs_reconciliation','succeeded'"))
        for statement in EXTRA:
            db.execute(statement)
        db.execute("INSERT INTO fixture_identity VALUES(1,%s) ON CONFLICT DO NOTHING",(uuid.uuid4().hex,))
        provider=db.execute("SELECT value FROM fixture_identity WHERE id=1").fetchone()[0] if profile.provider_mode=="fixture" else profile.provider_ref
        db.execute("INSERT INTO unified_profile VALUES(1,%s,%s,%s) ON CONFLICT DO NOTHING",
                   (profile.version,profile.canonical(),provider))
        if db.execute("SELECT version,config,provider_identity FROM unified_profile").fetchone()!=(profile.version,profile.canonical(),provider):
            raise ValueError("profile/provider mismatch; use a separate schema")

class UnifiedStore(PgStore):
    def __init__(self,dsn,profile,schema="agent_unified"):
        if schema=="agent_demo": raise ValueError("separate schema required")
        super().__init__(dsn,schema)
        self.profile=profile
        try:
            row=self.db.execute("SELECT version,config,provider_identity FROM unified_profile WHERE id=1").fetchone()
            if not row or row[:2]!=(profile.version,profile.canonical()):
                raise ValueError("profile mismatch")
            self.provider_identity=row[2]
        except BaseException:
            self.close()
            raise

    def submit_task(self,key,goal,require_approval=False):
        with self.db.transaction():
            rid,created=super().submit_task(key,goal,require_approval)
            if created:
                self.db.execute("INSERT INTO checkpoints(run_id,profile_version,phase,history) VALUES(%s,%s,'first_model',%s)",
                    (rid,self.profile.version,Jsonb([{"role":"user","content":goal}])))
            return rid,created

    def usage(self,rid):
        row=self.db.execute("""SELECT count(*),count(*) FILTER(WHERE state='known'),
            count(*) FILTER(WHERE state='unknown'),count(*) FILTER(WHERE state='pending'),
            coalesce(sum(total_tokens),0)::bigint,count(*) FILTER(WHERE NOT applied)
            FROM usage_ledger WHERE run_id=%s""",(rid,)).fetchone()
        return dict(zip(("reserved_calls","known_calls","unknown_calls","pending_calls","reported_total_tokens","unapplied_calls"),row))

    def task(self,rid):
        with self.db.transaction():
            self.db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            task=super().task(rid)
            if task is None: return None
            phase,version=self.db.execute("SELECT phase,profile_version FROM checkpoints WHERE run_id=%s",(rid,)).fetchone()
            task.update(phase=phase,model_profile=version,usage=self.usage(rid))
            op=self.db.execute("SELECT operation_id,state,execution_id,output FROM operation_ledger WHERE run_id=%s",(rid,)).fetchone()
            if op:
                task.update(dict(zip(("operation_id","operation_state","execution_id","tool_result"),op)))
            return task

    def claim(self,worker,ttl):
        if not 0<ttl<=3600: raise ValueError("invalid lease TTL")
        with self.db.transaction():
            row=self.db.execute("""SELECT r.id,r.state FROM runs r JOIN checkpoints c ON c.run_id=r.id
                WHERE r.state='queued'
                  OR (r.state='waiting_remote' AND c.available_at<=clock_timestamp())
                  OR (r.state IN ('running','cancel_requested') AND
                      (r.expiry IS NULL OR r.expiry<=clock_timestamp()) AND c.available_at<=clock_timestamp())
                ORDER BY c.available_at,r.created_at,r.id FOR UPDATE OF r SKIP LOCKED LIMIT 1""").fetchone()
            if not row: return None
            rid,state=row
            epoch=self.db.execute("""UPDATE runs SET state=%s,worker=%s,epoch=epoch+1,
                expiry=clock_timestamp()+%s*interval '1 second' WHERE id=%s RETURNING epoch""",
                ("cancel_requested" if state=="cancel_requested" else "running",worker,ttl,rid)).fetchone()[0]
            self._event(rid,"claimed",epoch)
            return Lease(rid,worker,epoch)

    def checkpoint(self,lease):
        with self.db.transaction():
            state=self.db.execute("SELECT state FROM runs WHERE id=%s FOR UPDATE",(lease.run_id,)).fetchone()[0]
            if state not in ("running","cancel_requested"): raise LostLease(lease)
            self._owned(lease,state)
            phase,history=self.db.execute("SELECT phase,history FROM checkpoints WHERE run_id=%s",(lease.run_id,)).fetchone()
            return state,phase,history

    def cancel(self,rid):
        with self.db.transaction():
            state,epoch=self.db.execute("SELECT state,epoch FROM runs WHERE id=%s FOR UPDATE",(rid,)).fetchone()
            if state in TERMINAL or state in (PARKED,"cancel_requested"): return
            if state in ("running","waiting_remote"):
                self.db.execute("UPDATE runs SET state='cancel_requested' WHERE id=%s",(rid,))
                self.db.execute("UPDATE checkpoints SET available_at=clock_timestamp() WHERE run_id=%s",(rid,))
                self._event(rid,"cancel_requested",epoch)
            else:
                # Queued after a model/tool step may have a committed operation;
                # cancellation preserves its result, not a rollback.
                self.db.execute("UPDATE operation_ledger SET state='canceled' WHERE run_id=%s AND state='planned'",(rid,))
                self._finish(rid,epoch,"canceled")

    def reap_canceled(self):
        raise RuntimeError("unified cancellation requires state reconciliation")

    def reserve(self,lease):
        with self.db.transaction():
            self._owned(lease)
            usage=self.usage(lease.run_id)
            if usage["unapplied_calls"] or usage["unknown_calls"]:
                self.park(lease,"model_outcome_uncertain")
                return None
            if usage["reserved_calls"]>=self.profile.max_calls or usage["reported_total_tokens"]>=self.profile.token_threshold:
                self._finish(lease.run_id,lease.epoch,"failed")
                return None
            req=uuid.uuid4().hex
            self.db.execute("INSERT INTO usage_ledger(request_id,run_id,epoch,profile_version,state) VALUES(%s,%s,%s,%s,'pending')",
                            (req,lease.run_id,lease.epoch,self.profile.version))
            self._event(lease.run_id,"model_reserved",lease.epoch)
            return req

    def settle(self,req,response_id,usage):
        values=tuple(usage.get(k) for k in ("prompt_tokens","completion_tokens","total_tokens")) if isinstance(usage,dict) else ()
        known=len(values)==3 and all(type(v) is int and 0<=v<=1000000000 for v in values) and values[0]+values[1]==values[2]
        response_id=response_id if isinstance(response_id,str) and len(response_id)<=256 else None
        self.db.execute("""UPDATE usage_ledger SET state=%s,prompt_tokens=%s,completion_tokens=%s,total_tokens=%s,response_id=%s
            WHERE request_id=%s AND state='pending'""",("known" if known else "unknown",*(values if known else (None,None,None)),response_id,req))

    def park(self,lease,kind,state="running"):
        with self.db.transaction():
            self._owned(lease,state)
            self.db.execute("UPDATE runs SET state=%s,worker=NULL,expiry=NULL WHERE id=%s",(PARKED,lease.run_id))
            self._event(lease.run_id,kind,lease.epoch)

    def model_committed(self,lease,req,phase,history,message):
        with self.db.transaction():
            self._owned(lease)
            row=self.db.execute("SELECT state,applied FROM usage_ledger WHERE request_id=%s AND run_id=%s AND epoch=%s FOR UPDATE",
                                (req,lease.run_id,lease.epoch)).fetchone()
            if row is None or row[1]: raise ValueError("invalid request")
            if row[0]!="known":
                self.park(lease,"model_usage_unknown")
                return
            if phase=="first_model":
                call=message["tool_calls"][0]
                self.db.execute("""INSERT INTO operation_ledger(run_id,operation_id,digest,provider,state,call_id)
                    VALUES(%s,%s,%s,%s,'planned',%s)""",
                    (lease.run_id,lease.run_id+":probe",DIGEST,self.provider_identity,call["id"]))
                next_phase="tool"
            else:
                next_phase="done"
            self.db.execute("UPDATE usage_ledger SET applied=true WHERE request_id=%s",(req,))
            self.db.execute("UPDATE checkpoints SET phase=%s,history=%s,available_at=clock_timestamp() WHERE run_id=%s",
                            (next_phase,Jsonb(history+[message]),lease.run_id))
            self._event(lease.run_id,"model_committed",lease.epoch)
            if next_phase=="done":
                self._finish(lease.run_id,lease.epoch,"succeeded",message["content"])
            else:
                self.db.execute("UPDATE runs SET state='queued',worker=NULL,expiry=NULL WHERE id=%s",(lease.run_id,))

    def prepare(self,lease,state):
        with self.db.transaction():
            self._owned(lease,state)
            op=self.db.execute("""SELECT operation_id,digest,provider,state,execution_id,call_id
                FROM operation_ledger WHERE run_id=%s""",(lease.run_id,)).fetchone()
            if op and op[3]=="planned" and state=="running":
                self.db.execute("UPDATE operation_ledger SET state='dispatching' WHERE run_id=%s",(lease.run_id,))
                self._event(lease.run_id,"remote_intent",lease.epoch)
            return op

    def observe(self,lease,obs):
        with self.db.transaction():
            state=self.db.execute("SELECT state FROM runs WHERE id=%s FOR UPDATE",(lease.run_id,)).fetchone()[0]
            if state not in ("running","cancel_requested"): raise LostLease(lease)
            self._owned(lease,state)
            eid,call_id=self.db.execute("SELECT execution_id,call_id FROM operation_ledger WHERE run_id=%s",(lease.run_id,)).fetchone()
            if (obs is None or not obs.execution_id or (eid and eid!=obs.execution_id)
                or obs.state not in ("running","completed","canceled") or not isinstance(obs.output,str) or len(obs.output)>8192):
                self.db.execute("UPDATE operation_ledger SET state='unknown' WHERE run_id=%s",(lease.run_id,))
                self.park(lease,"remote_unknown",state)
                return
            self.db.execute("UPDATE operation_ledger SET state=%s,execution_id=%s,output=%s WHERE run_id=%s",
                            (obs.state,obs.execution_id,obs.output,lease.run_id))
            self._event(lease.run_id,"remote_"+obs.state,lease.epoch)
            if obs.state=="running":
                self.db.execute("UPDATE checkpoints SET available_at=clock_timestamp()+interval '1 second' WHERE run_id=%s",(lease.run_id,))
                self.db.execute("UPDATE runs SET state=%s,worker=NULL,expiry=NULL WHERE id=%s",
                                ("cancel_requested" if state=="cancel_requested" else "waiting_remote",lease.run_id))
            elif state=="cancel_requested" or obs.state=="canceled":
                self._finish(lease.run_id,lease.epoch,"canceled")
            else:
                history=self.db.execute("SELECT history FROM checkpoints WHERE run_id=%s",(lease.run_id,)).fetchone()[0]
                history.append({"role":"tool","tool_call_id":call_id,"content":obs.output})
                self.db.execute("UPDATE checkpoints SET phase='final_model',history=%s,available_at=clock_timestamp() WHERE run_id=%s",
                                (Jsonb(history),lease.run_id))
                self.db.execute("UPDATE runs SET state='queued',worker=NULL,expiry=NULL WHERE id=%s",(lease.run_id,))

    def finish_cancel(self,lease):
        with self.db.transaction():
            self._owned(lease,"cancel_requested")
            op=self.db.execute("SELECT state FROM operation_ledger WHERE run_id=%s",(lease.run_id,)).fetchone()
            if op and op[0] not in ("planned","completed","canceled"):
                raise ValueError("remote cancellation must be confirmed")
            if op and op[0]=="planned":
                self.db.execute("UPDATE operation_ledger SET state='canceled' WHERE run_id=%s",(lease.run_id,))
            self._finish(lease.run_id,lease.epoch,"canceled")

class PgFixture:
    """Separate connection/transaction, same DB failure domain; never runs a command."""
    def __init__(self,dsn,schema="agent_unified",duration=2):
        self.db=open_db(dsn,schema)
        self.identity=self.db.execute("SELECT value FROM fixture_identity WHERE id=1").fetchone()[0]
        self.duration=duration
    def close(self): self.db.close()
    def _observe(self,op,digest=None,action="lookup"):
        with self.db.transaction():
            if action!="lookup":
                self.db.execute("""INSERT INTO fixture_executions(operation_id,digest,execution_id,state,ready_at)
                    VALUES(%s,%s,%s,%s,clock_timestamp()+%s*interval '1 second') ON CONFLICT DO NOTHING""",
                    (op,digest,uuid.uuid4().hex,"running" if action=="start" else "canceled",self.duration))
            row=self.db.execute("SELECT digest,execution_id,state,ready_at<=clock_timestamp(),output FROM fixture_executions WHERE operation_id=%s FOR UPDATE",(op,)).fetchone()
            if not row: return None
            if digest is not None and row[0]!=digest: raise ValueError("digest mismatch")
            if row[2]=="running":
                if row[3]:
                    self.db.execute("UPDATE fixture_executions SET state='completed',output='sandbox-ok' WHERE operation_id=%s",(op,))
                elif action=="cancel":
                    self.db.execute("UPDATE fixture_executions SET state='canceled' WHERE operation_id=%s",(op,))
            return Observation(*self.db.execute("SELECT execution_id,state,output FROM fixture_executions WHERE operation_id=%s",(op,)).fetchone())
    def start(self,op,digest): return self._observe(op,digest,"start")
    def lookup(self,op): return self._observe(op)
    def cancel(self,op,digest): return self._observe(op,digest,"cancel")
