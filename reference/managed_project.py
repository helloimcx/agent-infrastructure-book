"""Bind the existing project Harness to durable per-Run Sandbox allocation."""
import re
from dataclasses import asdict,dataclass
from project_store import ProjectStore,ProjectProfile,initialize_project,TEST_TOOL
from unified_store import Profile
from managed_control import initialize_control,reserve,ControlStore
from manifest_cas import ManifestCAS
from sandbox_pool import LeaseLost
from workspace_tools import digest

POOL_REF=re.compile(r"managed-project:[a-f0-9]{32}")


@dataclass(frozen=True)
class ManagedProfile(ProjectProfile):
    contract:str="managed-project-v1"

    def __post_init__(self):
        config=asdict(self);config["contract"]="fixed-probe-v1";Profile(**config)
        if self.contract!="managed-project-v1" or self.provider_mode!="fixture" or self.mode!="scripted" or not POOL_REF.fullmatch(self.provider_ref):
            raise ValueError("dedicated scripted managed project profile required")


def initialize_managed(dsn,profile,capacity=2,schema="agent_managed"):
    if not isinstance(profile,ManagedProfile) or schema in ("agent_project","agent_execution","agent_workspace","agent_harness","agent_unified","agent_demo","public"):
        raise ValueError("dedicated managed profile/schema required")
    initialize_project(dsn,profile,schema)
    initialize_control(dsn,schema,profile.provider_ref.split(":")[1],capacity)


class ManagedProjectStore(ProjectStore):
    def __init__(self,dsn,profile,schema="agent_managed"):
        if not isinstance(profile,ManagedProfile): raise ValueError("managed profile required")
        super().__init__(dsn,profile,schema)
        try:
            if self.db.execute("SELECT identity FROM sandbox_config WHERE id=1").fetchone()!=(profile.provider_ref.split(":")[1],):
                raise ValueError("managed pool mismatch")
        except BaseException: self.close();raise

    def reserve_resource(self,run_id):
        return reserve(self.db,run_id)

    def prepare_next(self,lease,state):
        with self.db.transaction():
            self._owned(lease,state)
            row=self.db.execute("""SELECT o.operation_id,o.state,i.tool_name,i.arguments FROM harness_operations o
                LEFT JOIN workspace_intents i USING(operation_id) WHERE o.run_id=%s AND o.state IN ('planned','dispatching','running')
                ORDER BY CASE o.state WHEN 'dispatching' THEN 0 WHEN 'running' THEN 1 ELSE 2 END,o.round_no,o.position LIMIT 1""",(lease.run_id,)).fetchone()
            if state=="running" and row and row[1]=="planned" and row[2]==self.test_tool:
                # Validate precondition before allocating. Parent remains authoritative.
                try:
                    self.validate_args(row[3]);payload,error=self.make_snapshot(lease,row[0],row[3])
                except (ValueError,TypeError): return super().prepare_next(lease,state)
                if error is None:
                    resource=self.reserve_resource(lease.run_id)
                    if resource is None or resource[1] in ("provisioning","waiting_node"):
                        self.db.execute("UPDATE checkpoints SET available_at=clock_timestamp()+interval '1 second' WHERE run_id=%s",(lease.run_id,))
                        self._event(lease.run_id,"sandbox_waiting",lease.epoch)
                        self._release(lease,"waiting_remote")
                        return None
                    if resource[1]!="ready":
                        self.park(lease,"sandbox_retired",state);return None
            return super().prepare_next(lease,state)

    def _task_projection(self,rid):
        task=super()._task_projection(rid)
        if task is not None:
            row=self.db.execute("SELECT resource_id,state,identity,claim_epoch,last_error FROM sandbox_resources WHERE run_id=%s",(rid,)).fetchone()
            task["sandbox"]=dict(zip(("resource_id","state","identity","claim_epoch","last_error"),row)) if row else None
        return task


class ManagedProvider:
    def __init__(self,control,driver,cas):
        if control.identity!=driver.identity: raise ValueError("driver identity mismatch")
        self.control,self.driver,self.cas=control,driver,cas
        self.identity="managed-project:"+driver.identity

    def for_lease(self,lease): return ScopedProvider(self,lease)


class ScopedProvider:
    def __init__(self,parent,lease): self.parent,self.lease=parent,lease

    def _invoke(self,action,oid,*args):
        p,l=self.parent,self.lease
        resource=p.control.authorize(l)
        if not oid.startswith(l.run_id+":"): raise ValueError("operation scope mismatch")
        if action in ("submit","cancel"):
            sha,payload=args
            if digest(payload)!=sha: raise ValueError("snapshot digest mismatch")
            ref=p.cas.put(l.run_id,payload)
            payload=p.cas.get(l.run_id,ref)
            if digest(payload)!=sha: raise ValueError("CAS snapshot mismatch")
            args=(sha,payload)
        result=p.driver.invoke(resource[0],l.run_id,resource[1],l.epoch,action,oid,*args)
        if p.control.authorize(l)!=resource: raise LeaseLost("resource binding changed")
        return result

    def submit(self,oid,sha,payload): return self._invoke("submit",oid,sha,payload)
    def lookup(self,oid): return self._invoke("lookup",oid)
    def cancel(self,oid,sha,payload): return self._invoke("cancel",oid,sha,payload)
