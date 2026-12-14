"""Remote execution contract lab, using a durable provider fixture, not a real sandbox."""
import argparse
import hashlib
import os
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from typing import Protocol

from agent_server import AgentStore, TERMINAL, make_server
from persistent_runtime import Lease, LostLease

COMMAND = "fixed-read-only-probe"
PARKED = "needs_reconciliation"

@dataclass(frozen=True)
class Observation:
    execution_id: str
    state: str
    output: str = ""

class Provider(Protocol):
    identity: str
    def start(self, operation_id: str, digest: str) -> Observation: ...
    def lookup(self, operation_id: str) -> Observation | None: ...
    def cancel(self, operation_id: str, digest: str) -> Observation: ...

class FixtureProvider:
    """Separate persistent database simulating keyed admission and cancel tombstones."""
    def __init__(self, path, clock=time.time, duration=2):
        self.db=sqlite3.connect(path, timeout=5, isolation_level=None)
        self.clock=clock
        self.duration=duration
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS provider_identity(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT);
        CREATE TABLE IF NOT EXISTS executions(
          op TEXT PRIMARY KEY, digest TEXT NOT NULL, id TEXT NOT NULL UNIQUE,
          state TEXT NOT NULL, ready REAL, output TEXT NOT NULL DEFAULT ''
        );
        """)
        self.db.execute("INSERT OR IGNORE INTO provider_identity VALUES (1,?)",(uuid.uuid4().hex,))
        self.identity=self.db.execute("SELECT value FROM provider_identity").fetchone()[0]

    def _observe(self, op, digest=None, action="lookup"):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row=self.db.execute("SELECT digest,id,state,ready,output FROM executions WHERE op=?",(op,)).fetchone()
            if row is None and action!="lookup":
                state="running" if action=="start" else "canceled"
                self.db.execute("INSERT INTO executions VALUES (?,?,?,?,?,?)",
                    (op,digest,uuid.uuid4().hex,state,self.clock()+self.duration,""))
                row=self.db.execute("SELECT digest,id,state,ready,output FROM executions WHERE op=?",(op,)).fetchone()
            if row is None:
                self.db.execute("COMMIT")
                return None
            if digest is not None and row[0]!=digest:
                raise ValueError("provider parameter conflict")
            if row[2]=="running":
                if row[3]<=self.clock():
                    self.db.execute("UPDATE executions SET state='completed',output='sandbox-ok' WHERE op=?",(op,))
                elif action=="cancel":
                    self.db.execute("UPDATE executions SET state='canceled' WHERE op=?",(op,))
            result=self.db.execute("SELECT id,state,output FROM executions WHERE op=?",(op,)).fetchone()
            self.db.execute("COMMIT")
            return Observation(*result)
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def start(self, op, digest):
        return self._observe(op,digest,"start")

    def lookup(self, op):
        return self._observe(op)

    def cancel(self, op, digest):
        # If cancel precedes a delayed start, preserve a durable tombstone.
        return self._observe(op,digest,"cancel")

    def close(self):
        self.db.close()


class RemoteStore(AgentStore):
    store_mode = "remote-fixture"

    def __init__(self,path,clock=time.time):
        super().__init__(path,clock)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS remote_ops(
          run_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE,
          digest TEXT NOT NULL, provider TEXT NOT NULL, state TEXT NOT NULL,
          execution_id TEXT, output TEXT
        );
        CREATE TABLE IF NOT EXISTS remote_poll(run_id TEXT PRIMARY KEY, available REAL NOT NULL);
        """)

    def task(self,run_id):
        # Keep status and remote operation observation in one SQLite read snapshot.
        with self.transaction():
            task=super().task(run_id)
            if task is not None:
                op=self.db.execute("SELECT operation_id,state,execution_id FROM remote_ops WHERE run_id=?",(run_id,)).fetchone()
                if op:
                    task.update(dict(zip(("operation_id","operation_state","execution_id"),op)))
            return task

    def cancel(self,run_id):
        with self.transaction():
            state,epoch=self.db.execute("SELECT state,epoch FROM runs WHERE id=?",(run_id,)).fetchone()
            if state in TERMINAL or state=="cancel_requested":
                return
            if state==PARKED:
                return # explicit reconciliation required; do not claim stopped
            has_op=self.db.execute("SELECT 1 FROM remote_ops WHERE run_id=?",(run_id,)).fetchone()
            next_state="cancel_requested" if has_op else "canceled"
            self.db.execute("UPDATE runs SET state=? WHERE id=?",(next_state,run_id))
            if not has_op:
                self.db.execute("UPDATE runs SET worker=NULL,expiry=NULL WHERE id=?",(run_id,))
            self._event(run_id,next_state,epoch)

    # Do not use the pure worker's automatic expiry-to-canceled rule.
    def reap_canceled(self):
        raise RuntimeError("remote cancellation requires provider observation")

    def claim(self,worker,ttl):
        if ttl<=0: raise ValueError("ttl must be positive")
        with self.transaction():
            now=self.clock()
            row=self.db.execute("""SELECT r.id,r.epoch,r.state FROM runs r
              LEFT JOIN remote_poll p ON p.run_id=r.id
              WHERE r.state='queued'
                OR (r.state='waiting_remote' AND p.available<=?)
                OR (r.state IN ('running','cancel_requested') AND (r.expiry IS NULL OR r.expiry<=?)
                    AND (p.available IS NULL OR p.available<=?))
              ORDER BY r.seq,r.id LIMIT 1""",(now,now,now)).fetchone()
            if row is None: return None
            rid,epoch,state=row
            epoch+=1
            state="cancel_requested" if state=="cancel_requested" else "running"
            self.db.execute("UPDATE runs SET state=?,epoch=?,worker=?,expiry=? WHERE id=?",
                            (state,epoch,worker,now+ttl,rid))
            self.db.execute("DELETE FROM remote_poll WHERE run_id=?",(rid,))
            self._event(rid,"remote_claimed",epoch)
            return Lease(rid,worker,epoch)

    def owned_state(self,lease):
        row=self.db.execute("""SELECT state FROM runs WHERE id=? AND worker=? AND epoch=?
            AND expiry>? AND state IN ('running','cancel_requested')""",
            (lease.run_id,lease.worker,lease.epoch,self.clock())).fetchone()
        if row is None: raise LostLease(lease)
        return row[0]

    def prepare(self,lease,provider_id):
        with self.transaction():
            state=self.owned_state(lease)
            op=self.db.execute("SELECT operation_id,digest,provider,execution_id FROM remote_ops WHERE run_id=?",
                               (lease.run_id,)).fetchone()
            fresh=op is None
            if fresh:
                if state=="cancel_requested": raise LostLease(lease)
                oid=lease.run_id+":probe"
                digest=hashlib.sha256(COMMAND.encode()).hexdigest()
                op=(oid,digest,provider_id,None)
                self.db.execute("INSERT INTO remote_ops VALUES (?,?,?,?, 'dispatching',NULL,NULL)",
                                (lease.run_id,oid,digest,provider_id))
                self._event(lease.run_id,"remote_intent",lease.epoch)
            return op,fresh,state

    def record(self,lease,obs,reason=None):
        with self.transaction():
            state=self.owned_state(lease)
            old=self.db.execute("SELECT execution_id FROM remote_ops WHERE run_id=?",(lease.run_id,)).fetchone()[0]
            if obs is not None and (not obs.execution_id or (old and old!=obs.execution_id)
                                    or obs.state not in ("running","completed","canceled")):
                obs=None
                reason="invalid_observation"
            if obs is None:
                next_state=PARKED
                op_state="unknown"
                kind=reason or "remote_unknown"
                self.db.execute("UPDATE remote_ops SET state=? WHERE run_id=?",(op_state,lease.run_id))
            else:
                op_state=obs.state
                self.db.execute("UPDATE remote_ops SET state=?,execution_id=?,output=? WHERE run_id=?",
                                (op_state,obs.execution_id,obs.output,lease.run_id))
                if op_state=="running":
                    next_state="cancel_requested" if state=="cancel_requested" else "waiting_remote"
                    self.db.execute("INSERT OR REPLACE INTO remote_poll VALUES (?,?)",
                                    (lease.run_id,self.clock()+1))
                    kind="remote_running"
                elif op_state=="canceled":
                    next_state="canceled"
                    kind="remote_canceled"
                else:
                    next_state="succeeded"
                    kind="remote_completed_after_cancel_request" if state=="cancel_requested" else "remote_completed"
                    self.db.execute("UPDATE requests SET result=? WHERE run_id=?",(obs.output,lease.run_id))
            self.db.execute("UPDATE runs SET state=?,worker=NULL,expiry=NULL WHERE id=?",(next_state,lease.run_id))
            self._event(lease.run_id,kind,lease.epoch)


def step(store,provider,worker,ttl=30,after_dispatch=lambda:None):
    lease=store.claim(worker,ttl)
    if lease is None: return False
    try:
        op,fresh,state=store.prepare(lease,provider.identity)
        oid,digest,bound,execution_id=op
        if bound!=provider.identity:
            store.record(lease,None,"provider_mismatch")
            return True
        try:
            if state=="cancel_requested":
                obs=provider.cancel(oid,digest)
            elif fresh:
                obs=provider.start(oid,digest)
                after_dispatch()
            else:
                # Never replay start just because a lookup returned no result.
                obs=provider.lookup(oid)
        except Exception:
            # A missing response is not a failed execution. Query once.
            try: obs=provider.lookup(oid)
            except Exception: obs=None
        store.record(lease,obs)
    except LostLease:
        pass # a new owner must reconcile the durable operation
    return True


class E2BRemoteStore(RemoteStore):
    store_mode = "remote-e2b-probe-v1"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role",choices=("api","worker"),required=True)
    parser.add_argument("--provider",choices=("fixture","e2b"),default="fixture")
    parser.add_argument("--db",default="remote-run-demo.db")
    parser.add_argument("--provider-db",default="remote-provider-demo.db")
    parser.add_argument("--sandbox-id")
    parser.add_argument("--namespace")
    parser.add_argument("--confirm-live",action="store_true")
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args()
    store_type=E2BRemoteStore if args.provider=="e2b" else RemoteStore
    if args.role=="api":
        token=os.environ.get("AGENT_DEMO_TOKEN","")
        if not token: parser.error("set AGENT_DEMO_TOKEN")
        with make_server(args.db,token,args.port,store_factory=store_type) as server:
            try: server.serve_forever()
            except KeyboardInterrupt: pass
    else:
        if args.provider=="e2b":
            if not args.confirm_live or not args.sandbox_id or not args.namespace:
                parser.error("E2B worker requires --confirm-live, --sandbox-id and --namespace")
            from e2b_operation_provider import E2BOperationProvider
            provider=E2BOperationProvider(args.sandbox_id,args.namespace)
            provider.check()
            with closing(store_type(args.db)) as store:
                worker=uuid.uuid4().hex
                try:
                    while True:
                        if not step(store,provider,worker,ttl=90): time.sleep(.1)
                except KeyboardInterrupt: pass
        else:
            if os.path.realpath(args.db)==os.path.realpath(args.provider_db):
                parser.error("use separate run and provider databases")
            with closing(store_type(args.db)) as store, closing(FixtureProvider(args.provider_db)) as provider:
                worker=uuid.uuid4().hex
                try:
                    while True:
                        if not step(store,provider,worker): time.sleep(.1)
                except KeyboardInterrupt: pass

if __name__=="__main__": main()
