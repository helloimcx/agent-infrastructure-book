"""Bounded multi-round Harness: separate schema, per-call remote intent and batch barrier."""
from contextlib import closing
from dataclasses import asdict, dataclass

from psycopg.types.json import Jsonb
from agent_server import TERMINAL
from persistent_runtime import LostLease
from pg_store import PgStore, open_db
from unified_store import Profile, UnifiedStore, initialize_unified, DIGEST, PARKED

MAX_BATCH = 4

@dataclass(frozen=True)
class HarnessProfile(Profile):
    max_calls: int = 6
    contract: str = "bounded-probe-harness-v1"

    def __post_init__(self):
        config = asdict(self)
        config["contract"] = "fixed-probe-v1"
        Profile(**config)
        if self.contract != "bounded-probe-harness-v1" or self.provider_mode != "fixture":
            raise ValueError("bounded harness requires fixture provider")

DDL = """CREATE TABLE IF NOT EXISTS harness_operations (
    operation_id text PRIMARY KEY, run_id text NOT NULL REFERENCES runs(id),
    round_no integer NOT NULL, position integer NOT NULL,
    call_id text NOT NULL, digest text NOT NULL, provider text NOT NULL,
    state text NOT NULL CHECK(state IN ('planned','dispatching','running','completed','canceled','unknown')),
    execution_id text, output text, available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(run_id,round_no,position), UNIQUE(run_id,call_id))"""


def initialize_harness(dsn, profile, schema="agent_harness"):
    if not isinstance(profile, HarnessProfile) or schema in ("agent_demo", "agent_unified", "public"):
        raise ValueError("use a dedicated harness schema and profile")
    # The immutable profile contract prevents incompatible schema reuse.
    initialize_unified(dsn, profile, schema)
    with closing(open_db(dsn, schema)) as db, db.transaction():
        db.execute(DDL)


class HarnessStore(UnifiedStore):
    def __init__(self, dsn, profile, schema="agent_harness"):
        if not isinstance(profile, HarnessProfile) or schema in ("agent_demo", "agent_unified", "public"):
            raise ValueError("use a dedicated harness schema and profile")
        super().__init__(dsn, profile, schema)
        try:
            self.db.execute("SELECT 1 FROM harness_operations LIMIT 1")
        except BaseException:
            self.close()
            raise

    def task(self, rid):
        with self.db.transaction():
            self.db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return self._task_projection(rid)

    def _task_projection(self, rid):
        task = PgStore.task(self, rid)
        if task is None:
            return None
        phase, version = self.db.execute("SELECT phase,profile_version FROM checkpoints WHERE run_id=%s", (rid,)).fetchone()
        ops = self.db.execute("""SELECT operation_id,round_no,position,call_id,state,execution_id,output
            FROM harness_operations WHERE run_id=%s ORDER BY round_no,position""", (rid,)).fetchall()
        task.update(phase=phase, model_profile=version, usage=self.usage(rid), operations=[
            dict(zip(("operation_id","round","position","call_id","state","execution_id","output"), op)) for op in ops])
        return task

    def model_committed(self, lease, req, phase, history, message):
        with self.db.transaction():
            self._owned(lease)
            actual = self.db.execute("SELECT phase,history FROM checkpoints WHERE run_id=%s", (lease.run_id,)).fetchone()
            if actual != (phase, history) or phase not in ("first_model", "final_model"):
                raise ValueError("checkpoint mismatch")
            row = self.db.execute("""SELECT state,applied FROM usage_ledger
                WHERE request_id=%s AND run_id=%s AND epoch=%s FOR UPDATE""", (req,lease.run_id,lease.epoch)).fetchone()
            if not row or row[1]:
                raise ValueError("invalid request")
            if row[0] != "known":
                self.park(lease, "model_usage_unknown")
                return
            calls = message.get("tool_calls", [])
            round_no = self.usage(lease.run_id)["reserved_calls"]
            self.db.execute("UPDATE usage_ledger SET applied=true WHERE request_id=%s", (req,))
            # Do not start a batch if no further model turn can be admitted.
            exhausted = calls and (round_no >= self.profile.max_calls or
                                   self.usage(lease.run_id)["reported_total_tokens"] >= self.profile.token_threshold)
            next_phase = "done" if exhausted or not calls else "tool"
            if next_phase == "tool":
                for position, call in enumerate(calls):
                    self._plan_operation(lease,round_no,position,call)
            self.db.execute("UPDATE checkpoints SET phase=%s,history=%s,available_at=clock_timestamp() WHERE run_id=%s",
                            (next_phase,Jsonb(history+[message]),lease.run_id))
            self._event(lease.run_id,"model_committed",lease.epoch)
            if exhausted:
                self._event(lease.run_id,"batch_budget_exhausted",lease.epoch)
                self._finish(lease.run_id,lease.epoch,"failed")
            elif next_phase == "done":
                self.finish_model_answer(lease,message)
            else:
                self._release(lease,"queued")

    def finish_model_answer(self,lease,message):
        self._finish(lease.run_id,lease.epoch,"succeeded",message["content"])

    def _plan_operation(self, lease, round_no, position, call):
        self.db.execute("""INSERT INTO harness_operations(operation_id,run_id,round_no,position,call_id,digest,provider,state)
            VALUES(%s,%s,%s,%s,%s,%s,%s,'planned')""",
            (f"{lease.run_id}:{round_no}:{position}",lease.run_id,round_no,position,call["id"],DIGEST,self.provider_identity))

    def _release(self, lease, state):
        self.db.execute("UPDATE runs SET state=%s,worker=NULL,expiry=NULL WHERE id=%s", (state,lease.run_id))

    def cancel(self, rid):
        with self.db.transaction():
            state, epoch = self.db.execute("SELECT state,epoch FROM runs WHERE id=%s FOR UPDATE", (rid,)).fetchone()
            if state in TERMINAL or state in (PARKED,"cancel_requested"):
                return
            self.db.execute("UPDATE harness_operations SET state='canceled' WHERE run_id=%s AND state='planned'", (rid,))
            active = self.db.execute("SELECT 1 FROM harness_operations WHERE run_id=%s AND state IN ('dispatching','running') LIMIT 1", (rid,)).fetchone()
            if state == "running" or active:
                self.db.execute("UPDATE runs SET state='cancel_requested' WHERE id=%s", (rid,))
                self.db.execute("UPDATE checkpoints SET available_at=clock_timestamp() WHERE run_id=%s", (rid,))
                self._event(rid,"cancel_requested",epoch)
            else:
                self._finish(rid,epoch,"canceled")

    def prepare(self, lease, state):
        with self.db.transaction():
            self._owned(lease,state)
            if state == "cancel_requested":
                self.db.execute("UPDATE harness_operations SET state='canceled' WHERE run_id=%s AND state='planned'", (lease.run_id,))
            # Recover uncertain dispatches first, then dispatch siblings before polling
            # running calls. Several executions may be outstanding together.
            op = self.db.execute("""SELECT operation_id,digest,provider,state,execution_id,call_id FROM harness_operations
                WHERE run_id=%s AND (state='planned' OR (state IN ('dispatching','running')
                    AND (available_at<=clock_timestamp() OR %s='cancel_requested')))
                ORDER BY CASE state WHEN 'dispatching' THEN 0 WHEN 'planned' THEN 1 ELSE 2 END,available_at,round_no,position LIMIT 1""", (lease.run_id,state)).fetchone()
            if op and op[3] == "planned":
                self.db.execute("UPDATE harness_operations SET state='dispatching' WHERE operation_id=%s", (op[0],))
                self._event(lease.run_id,"remote_intent",lease.epoch)
            if not op:
                self._advance(lease,state)
            return op

    def _advance(self, lease, state):
        pending = self.db.execute("""SELECT min(available_at),count(*) FILTER(WHERE state='planned')
            FROM harness_operations WHERE run_id=%s AND state IN ('planned','dispatching','running')""", (lease.run_id,)).fetchone()
        if pending[0] is not None:
            self.db.execute("UPDATE checkpoints SET available_at=%s WHERE run_id=%s", (pending[0],lease.run_id))
            self._release(lease,"cancel_requested" if state=="cancel_requested" else ("queued" if pending[1] else "waiting_remote"))
            return
        if state == "cancel_requested" or self.db.execute("SELECT 1 FROM harness_operations WHERE run_id=%s AND state='canceled' LIMIT 1", (lease.run_id,)).fetchone():
            self._finish(lease.run_id,lease.epoch,"canceled")
            return
        phase, history = self.db.execute("SELECT phase,history FROM checkpoints WHERE run_id=%s", (lease.run_id,)).fetchone()
        if phase != "tool":
            raise ValueError("expected tool checkpoint")
        round_no = self.usage(lease.run_id)["reserved_calls"]
        results = self.db.execute("""SELECT call_id,output,state FROM harness_operations
            WHERE run_id=%s AND round_no=%s ORDER BY position""", (lease.run_id,round_no)).fetchall()
        expected = [call["id"] for call in history[-1]["tool_calls"]]
        if [r[0] for r in results] != expected or any(r[2]!="completed" for r in results):
            self.park(lease,"batch_incomplete",state)
            return
        history += [{"role":"tool","tool_call_id":cid,"content":output} for cid,output,_ in results]
        self.db.execute("UPDATE checkpoints SET phase='final_model',history=%s,available_at=clock_timestamp() WHERE run_id=%s",
                        (Jsonb(history),lease.run_id))
        self._event(lease.run_id,"batch_committed",lease.epoch)
        self._release(lease,"queued")

    def observe(self, lease, oid, obs):
        with self.db.transaction():
            state = self.db.execute("SELECT state FROM runs WHERE id=%s FOR UPDATE", (lease.run_id,)).fetchone()[0]
            if state not in ("running","cancel_requested"):
                raise LostLease(lease)
            self._owned(lease,state)
            row = self.db.execute("SELECT execution_id,state FROM harness_operations WHERE run_id=%s AND operation_id=%s", (lease.run_id,oid)).fetchone()
            if not row or row[1] not in ("dispatching","running"):
                raise ValueError("invalid operation observation")
            eid = row[0]
            if (obs is None or not isinstance(obs.execution_id,str) or not 0<len(obs.execution_id)<=256 or "\x00" in obs.execution_id
                or (eid and eid!=obs.execution_id) or obs.state not in ("running","completed","canceled")
                or not isinstance(obs.output,str) or len(obs.output)>8192 or "\x00" in obs.output):
                self.db.execute("UPDATE harness_operations SET state='unknown' WHERE operation_id=%s", (oid,))
                self.park(lease,"remote_unknown",state)
                return
            self.db.execute("""UPDATE harness_operations SET state=%s,execution_id=%s,output=%s,
                available_at=clock_timestamp()+interval '1 second' WHERE operation_id=%s""", (obs.state,obs.execution_id,obs.output,oid))
            self._event(lease.run_id,"remote_"+obs.state,lease.epoch)
            # An unexpected provider cancellation requests cancellation of siblings.
            if obs.state == "canceled" and state == "running":
                state = "cancel_requested"
                self.db.execute("UPDATE runs SET state=%s WHERE id=%s", (state,lease.run_id))
                self.db.execute("UPDATE harness_operations SET state='canceled' WHERE run_id=%s AND state='planned'", (lease.run_id,))
            self._advance(lease,state)

    def finish_cancel(self, lease):
        raise RuntimeError("use prepare to reconcile the entire batch")

