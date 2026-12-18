"""Portable verified-project restore into a fresh Run (not a guest snapshot)."""
import json
import os
from contextlib import closing
from agent_server import Conflict,make_server
from artifact_broker import owned_bundle
from lifecycle_db import initialize_lifecycle
from llm_command_project import submit_project
from secure_cell_db import load_secure_cell,scoped_dsn
from tenant_command_service import main
from tenant_command_store import TenantCommandStore,ScopedTenantStore
from tenant_contract import Grants


class RestoreStore(TenantCommandStore):
    def lineage(self,principal,key):
        row=self.db.execute("""SELECT l.source_run_id,l.source_digest FROM runs r
            LEFT JOIN run_restore_lineage l ON l.run_id=r.id WHERE r.request_key=%s""",(principal.key(key),)).fetchone()
        return row

    def submit_owned(self,principal,key,goal,gated,project):
        with self.db.transaction():
            self.policy(lock=True)
            row=self.lineage(principal,key)
            if row and row[0] is not None:raise Conflict("idempotency key belongs to restore")
            return super().submit_owned(principal,key,goal,gated,project)

    def restore(self,principal,key,goal,gated,source):
        if principal.tenant!=self.cell.tenant:raise ValueError("tenant mismatch")
        with self.db.transaction():
            self.policy(lock=True)
            sha,raw=owned_bundle(self.db,principal,source)
            expected=(source,sha)
            prior=self.lineage(principal,key)
            if prior is not None and prior!=expected:raise Conflict("idempotency restore lineage mismatch")
            project={"files":[{"path":f["path"],"content":f["content"]} for f in json.loads(raw)["files"]]}
            rid,created=super().submit_owned(principal,key,goal,gated,project)
            if created:self.db.execute("INSERT INTO run_restore_lineage VALUES(%s,%s,%s)",(rid,source,sha))
            return rid,created


class ScopedRestoreStore(ScopedTenantStore):
    def restore(self,key,goal,gated,source):
        return self.store.restore(self.principal,key,goal,gated,source)

    def task(self,rid):
        result=super().task(rid)
        if result is not None:
            row=self.store.db.execute("SELECT source_run_id,source_digest FROM run_restore_lineage WHERE run_id=%s",(rid,)).fetchone()
            result["restore_lineage"]=dict(zip(("source_run_id","source_digest"),row)) if row else None
        return result


def submit(store,key,goal,gated,data):
    if set(data) in ({"goal","resume_from"},{"goal","resume_from","require_approval"}):
        return store.restore(key,goal,gated,data["resume_from"])
    return submit_project(store,key,goal,gated,data)


def initialize(dsn,cell,profile,bindings):
    if os.getenv("AGENT_SECURITY_BOOTSTRAP")!="1":raise ValueError("explicit dedicated DB bootstrap required")
    initialize_lifecycle(dsn,cell,profile,bindings,os.environ["AGENT_RUNTIME_DB_PASSWORD"],
        os.environ["AGENT_ARTIFACT_DB_PASSWORD"],os.environ["AGENT_GC_DB_PASSWORD"])


def gateway(dsn,bind,port):
    grants=Grants(json.loads(os.environ["AGENT_TENANT_GRANTS"]))
    passwords=json.loads(os.environ["AGENT_RUNTIME_DB_PASSWORDS"])
    tenants={p.tenant for _,p in grants.entries}
    if set(passwords)!=tenants or len(set(passwords.values()))!=len(tenants):raise ValueError("distinct cell runtime credentials required")
    cells={}
    for t in sorted(tenants):
        ds=scoped_dsn(dsn,t,"runtime",passwords[t]);cell,_,profile=load_secure_cell(ds,t)
        with closing(RestoreStore(ds,cell,profile)) as store:
            store.db.execute("SELECT 1 FROM run_restore_lineage LIMIT 1")
        cells[t]=(ds,cell,profile)
    def factory(principal):
        return ScopedRestoreStore(RestoreStore(*cells[principal.tenant]),principal)
    with make_server(dsn,None,port,bind_host=bind,submit_handler=submit,max_run_body=262144,
                     authenticate=grants.authenticate,scoped_store_factory=factory) as server:server.serve_forever()


if __name__=="__main__":main(load=load_secure_cell,initialize=initialize,serve_gateway=gateway)
