"""Tenant cell admission and narrow authenticated API capability."""
from contextlib import closing
from agent_server import Conflict,QuotaExceeded
from llm_command_project import LLMCommandStore,initialize_llm_cluster
from pg_store import open_db
from tenant_directory import reserve_cell,mark_ready,config

POLICY="""CREATE TABLE IF NOT EXISTS tenant_cell_policy (
    id integer PRIMARY KEY CHECK(id=1), tenant text NOT NULL, cluster_id text NOT NULL,
    profile_version text NOT NULL, max_outstanding integer NOT NULL CHECK(max_outstanding>0),
    max_model_requests integer NOT NULL CHECK(max_model_requests>0))"""
OWNERS="""CREATE TABLE IF NOT EXISTS tenant_run_owners (
    run_id text PRIMARY KEY REFERENCES runs(id), user_id text NOT NULL, project_id text NOT NULL)"""


def verify_profile(cell,profile):
    if cell.profile_version!=profile.version or profile.provider_ref!="managed-project:"+cell.cluster_id:raise ValueError("tenant/profile mismatch")


def initialize_tenant(dsn,cell,profile,bindings):
    verify_profile(cell,profile)
    reserve_cell(dsn,cell,bindings)
    initialize_llm_cluster(dsn,profile,bindings,cell.schema)
    with closing(open_db(dsn,cell.schema)) as db,db.transaction():
        db.execute(POLICY);db.execute(OWNERS)
        db.execute("INSERT INTO tenant_cell_policy VALUES(1,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",config(cell))
        if db.execute("SELECT tenant,cluster_id,profile_version,max_outstanding,max_model_requests FROM tenant_cell_policy WHERE id=1").fetchone()!=config(cell):raise ValueError("tenant policy mismatch")
        # Never silently expose orphaned data from another entry point.
        if db.execute("SELECT 1 FROM runs r LEFT JOIN tenant_run_owners o ON r.id=o.run_id WHERE o.run_id IS NULL LIMIT 1").fetchone():raise ValueError("unowned runs in tenant schema")
    mark_ready(dsn,cell)


class TenantCommandStore(LLMCommandStore):
    def __init__(self,dsn,cell,profile):
        verify_profile(cell,profile)
        super().__init__(dsn,profile,cell.schema)
        self.cell=cell
        try:
            self.policy()
            self.db.execute("SELECT 1 FROM tenant_run_owners LIMIT 1")
        except BaseException:self.close();raise

    def policy(self,lock=False):
        row=self.db.execute("SELECT tenant,cluster_id,profile_version,max_outstanding,max_model_requests FROM tenant_cell_policy WHERE id=1"+(" FOR UPDATE" if lock else "")).fetchone()
        if row!=config(self.cell):raise ValueError("tenant policy mismatch")

    def submit_project(self,*_):
        raise ValueError("authenticated principal required")

    def submit_owned(self,principal,key,goal,gated,project):
        if principal.tenant!=self.cell.tenant:raise ValueError("tenant mismatch")
        scoped_key=principal.key(key)
        with self.db.transaction():
            self.policy(lock=True)
            existing=self.db.execute("SELECT id FROM runs WHERE request_key=%s",(scoped_key,)).fetchone()
            if existing is None:
                active=self.db.execute("""SELECT count(*) FROM runs r LEFT JOIN sandbox_resources s ON s.run_id=r.id
                    WHERE r.state NOT IN ('succeeded','failed','canceled') OR (s.resource_id IS NOT NULL AND s.state!='destroyed')""").fetchone()[0]
                if active>=self.cell.max_outstanding:raise QuotaExceeded("outstanding run quota")
            rid,created=super().submit_project(scoped_key,goal,gated,project)
            owner=(principal.user,principal.project)
            if created:self.db.execute("INSERT INTO tenant_run_owners VALUES(%s,%s,%s)",(rid,*owner))
            elif self.db.execute("SELECT user_id,project_id FROM tenant_run_owners WHERE run_id=%s",(rid,)).fetchone()!=owner:raise Conflict("idempotency ownership mismatch")
            return rid,created

    def reserve(self,lease):
        # All replicas reserve under the same cell lock. An uncertain reservation
        # remains charged; existing per-run uncertainty handling takes priority.
        with self.db.transaction():
            self.policy(lock=True)
            self._owned(lease)
            usage=self.usage(lease.run_id)
            if not usage["unapplied_calls"] and not usage["unknown_calls"]:
                count=self.db.execute("SELECT count(*) FROM usage_ledger").fetchone()[0]
                if count>=self.cell.max_model_requests:
                    self._event(lease.run_id,"tenant_model_quota_exhausted",lease.epoch)
                    self._finish(lease.run_id,lease.epoch,"failed","Tenant model request quota exhausted.")
                    return None
            return super().reserve(lease)


class ScopedTenantStore:
    """No unscoped passthrough; every public object/action checks immutable ownership."""
    def __init__(self,store,principal):
        if store.cell.tenant!=principal.tenant:raise ValueError("tenant mismatch")
        self.store=store;self.principal=principal

    def close(self):self.store.close()

    def owns(self,rid):
        return self.store.db.execute("SELECT user_id,project_id FROM tenant_run_owners WHERE run_id=%s",(rid,)).fetchone()==(self.principal.user,self.principal.project)

    def submit_project(self,key,goal,gated,project):return self.store.submit_owned(self.principal,key,goal,gated,project)

    def task(self,rid):
        if not self.owns(rid):return None
        task=self.store.task(rid)
        if task is not None:task["scope"]={"tenant":self.principal.tenant,"user":self.principal.user,"project":self.principal.project}
        return task

    def events(self,rid,after=0):return self.store.events(rid,after) if self.owns(rid) else []

    def cancel(self,rid):
        if not self.owns(rid):raise Conflict("run not found")
        return self.store.cancel(rid)

    def decide(self,rid,approval_id,approve):
        if not self.owns(rid):raise Conflict("run not found")
        return self.store.decide(rid,approval_id,approve)
