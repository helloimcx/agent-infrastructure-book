"""Network-managed project profile and durable bounded receipt recovery policy."""
from dataclasses import asdict,dataclass
from contextlib import closing

from managed_project import ManagedProfile,ManagedProjectStore,initialize_managed
from pg_store import open_db
from persistent_runtime import LostLease
from remote_sandbox import TransportUnavailable

MAX_TRANSPORT_DEFERRALS=5

@dataclass(frozen=True)
class RemoteManagedProfile(ManagedProfile):
    contract:str="remote-managed-project-v1"
    def __post_init__(self):
        cfg=asdict(self);cfg["contract"]="managed-project-v1";ManagedProfile(**cfg)
        if self.contract!="remote-managed-project-v1": raise ValueError("dedicated remote profile required")


def initialize_remote(dsn,profile,capacity=2,schema="agent_remote_managed"):
    if not isinstance(profile,RemoteManagedProfile) or schema=="agent_managed": raise ValueError("dedicated remote profile/schema required")
    initialize_managed(dsn,profile,capacity,schema)
    with closing(open_db(dsn,schema)) as db,db.transaction():
        db.execute("""CREATE TABLE IF NOT EXISTS provider_transport_deferrals(
            operation_id text PRIMARY KEY REFERENCES harness_operations(operation_id),
            count integer NOT NULL CHECK(count>0))""")


class RemoteProjectStore(ManagedProjectStore):
    def __init__(self,dsn,profile,schema="agent_remote_managed"):
        if not isinstance(profile,RemoteManagedProfile): raise ValueError("remote managed profile required")
        super().__init__(dsn,profile,schema)
        try: self.db.execute("SELECT 1 FROM provider_transport_deferrals LIMIT 1")
        except BaseException: self.close();raise

    def defer_provider_error(self,lease,oid,first_error,lookup_error):
        # Unavailable transport is different from rejected/missing/invalid receipts.
        # Never retry a submit blindly: next claim sees dispatching and does lookup.
        if not isinstance(first_error,TransportUnavailable) or not isinstance(lookup_error,TransportUnavailable): return False
        with self.db.transaction():
            row=self.db.execute("SELECT state FROM runs WHERE id=%s FOR UPDATE",(lease.run_id,)).fetchone()
            if not row or row[0] not in ("running","cancel_requested"): raise LostLease(lease)
            state=row[0];self._owned(lease,state)
            op=self.db.execute("SELECT state FROM harness_operations WHERE run_id=%s AND operation_id=%s",(lease.run_id,oid)).fetchone()
            if not op or op[0] not in ("dispatching","running"): return False
            count=self.db.execute("""INSERT INTO provider_transport_deferrals VALUES(%s,1)
                ON CONFLICT(operation_id) DO UPDATE SET count=provider_transport_deferrals.count+1 RETURNING count""",(oid,)).fetchone()[0]
            if count>MAX_TRANSPORT_DEFERRALS: return False
            self.db.execute("UPDATE harness_operations SET available_at=clock_timestamp()+interval '1 second' WHERE operation_id=%s",(oid,))
            self.db.execute("UPDATE checkpoints SET available_at=clock_timestamp()+interval '1 second' WHERE run_id=%s",(lease.run_id,))
            self._event(lease.run_id,"provider_transport_deferred",lease.epoch)
            self._release(lease,"cancel_requested" if state=="cancel_requested" else "waiting_remote")
            return True

    def _task_projection(self,rid):
        task=super()._task_projection(rid)
        if task is not None:
            counts=dict(self.db.execute("""SELECT o.operation_id,d.count FROM harness_operations o JOIN provider_transport_deferrals d
                USING(operation_id) WHERE o.run_id=%s""",(rid,)).fetchall())
            for op in task["operations"]:
                op["transport_deferrals"]=counts.get(op["operation_id"],0)
        return task
