"""CI integration: real PostgreSQL, HTTP model broker, Docker receipt and observer."""
import json
import os
import time
import uuid
from contextlib import closing,ExitStack
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from psycopg import errors
from pg_store import open_db
from secure_cell_db import scoped_dsn,load_secure_cell,assert_login
from tenant_command_store import TenantCommandStore
from tenant_contract import Principal
from cluster_control import ClusterControl
from command_cluster_nodes import CommandNodeRouter
from command_cas import CommandCAS
from managed_project import ManagedProvider
from identity_tenant_service import model_factory
from llm_command_worker import step
from workspace_tools import tool_definitions
from reconciliation_controller import discover
from reconciliation_operator import approve
from smoke_tenant_cluster import PROJECT
from llm_http_fixture import SOURCE,TEST,FIXED,TEST_CONTENT

def until(fn,timeout=90):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        result=fn()
        if result:return result
        time.sleep(.2)
    raise AssertionError("timed out")

def denied(kind,fn):
    try:fn()
    except kind:return
    raise AssertionError("expected rejection")

def http(port,path,token=None):
    req=Request(f"http://127.0.0.1:{port}"+path,headers={"Authorization":"Bearer "+token} if token else {})
    try:
        with urlopen(req,timeout=10) as r:return r.status,r.read().decode()
    except HTTPError as e:return e.code,e.read().decode()

class Fault:
    """Initial submission reaches actual provider. Lose both response and lookup."""
    def __init__(self,provider,loss):
        self.provider=provider;self.identity=provider.identity;self.loss=loss
        self.submissions=[];self.lookups=0
    def for_lease(self,lease):
        parent=self;scoped=self.provider.for_lease(lease)
        class Scoped:
            def submit(self,oid,sha,payload):
                parent.submissions.append(oid)
                if not parent.loss:raise AssertionError("recovery attempted submit")
                parent.observed=scoped.submit(oid,sha,payload)
                raise RuntimeError("injected response loss")
            def lookup(self,oid):
                parent.lookups+=1
                if parent.loss:raise RuntimeError("injected lookup loss")
                return scoped.lookup(oid)
            def cancel(self,*args):raise AssertionError("unexpected cancel")
        return Scoped()

def main():
    runtime=os.environ["AGENT_PG_DSN"];tenant="alpha"
    dsns={role:scoped_dsn(runtime,tenant,role,os.environ["AGENT_TEST_"+role.upper()+"_PASSWORD"]) for role in ("observer","reconciler","recovery")}
    token=os.environ["AGENT_TEST_TRACE_TOKEN"];beta=os.environ["AGENT_TEST_B_TRACE_TOKEN"]
    cell,bindings,profile=load_secure_cell(runtime,tenant)
    with ExitStack() as stack:
        con=lambda obj:stack.enter_context(closing(obj))
        store=con(TenantCommandStore(runtime,cell,profile))
        control=con(ClusterControl(runtime,cell.schema,cell.cluster_id))
        driver=CommandNodeRouter(cell.cluster_id,bindings,json.loads(os.environ["AGENT_CLUSTER_TOKENS"]),"worker",control.route,profile.image_id,True)
        provider=ManagedProvider(control,driver,CommandCAS(os.environ["AGENT_MANAGED_CAS"]))
        model=model_factory(profile,tool_definitions(store.registry))
        dbs={role:con(open_db(dsn,cell.schema)) for role,dsn in dsns.items()}
        for role,db in dbs.items():assert_login(db,tenant,role)
        obs,ctl,op=(dbs[x] for x in ("observer","reconciler","recovery"))
        for db,sql in (
            (obs,"SELECT goal FROM runs"),(obs,"SELECT history FROM checkpoints"),(obs,"SELECT log FROM command_receipts"),
            (obs,"SELECT token_digest FROM model_capabilities"),(obs,"UPDATE runs SET state='failed'"),
            (ctl,"SELECT * FROM reconciliation_cases"),(ctl,"DELETE FROM reconciliation_snapshots"),
            (ctl,"SELECT approve_reconciliation(NULL,NULL,NULL,NULL,NULL,NULL)"),
            (op,"SELECT history FROM checkpoints"),(op,"UPDATE runs SET state='failed'"),
            (op,"SELECT * FROM agent_tenant_beta.reconciliation_cases"),
            (op,"SELECT discover_reconciliations(1)"),(obs,"SELECT * FROM agent_tenant_beta.runs"),
            (store.db,"SELECT * FROM reconciliation_cases")):
            denied(errors.InsufficientPrivilege,lambda:db.execute(sql))
        print("Dedicated least-privilege roles and cross-cell denial verified",flush=True)
        def submit(goal,project=PROJECT):
            rid,created=store.submit_owned(Principal(tenant,"alice","repo"),uuid.uuid4().hex,goal,False,project);assert created
            return rid
        def drive(rid,wanted,p=provider):
            def advance():
                t=store.task(rid)
                if t["state"]==wanted:return t
                assert t["state"] not in ("succeeded","failed","canceled","needs_reconciliation"),t["state"]
                step(store,model,p,uuid.uuid4().hex)
            return until(advance)
        def case(rid,revision=1):
            row=op.execute("SELECT parked_epoch,revision,kind,evidence,status FROM reconciliation_cases WHERE run_id=%s ORDER BY parked_epoch DESC LIMIT 1",(rid,)).fetchone()
            return row if row and row[1]>=revision else None
        def decision(rid,c,action,key=None):
            return approve(dsns["recovery"],tenant,rid,c[0],c[1],key or uuid.uuid4().hex,action,"a"*64)
        def trace(rid):
            status,raw=http(8777,"/trace/"+rid,token);assert status==200
            assert all(x not in raw for x in ("echo-secret","fixture-response","ci-model-alpha-token","def multiply","log_preview","log_b64","history","token_digest"))
            return json.loads(raw)
        def metric(line):
            status,raw=http(8777,"/metrics");assert status==200 and line in raw,raw
            return raw
        until(lambda:http(8777,"/health")[0]==200)
        rid=submit("echo-secret")
        parked=drive(rid,"needs_reconciliation")
        c=until(lambda:case(rid));assert c[2]=="model_uncertain"
        assert parked["usage"]["unknown_calls"]==1 and c[3]["usage"][0]["capability_state"]=="unusable"
        assert discover(dsns["reconciler"],tenant)==0
        assert rid not in metric('agent_runs{state="needs_reconciliation"} 1')
        assert trace(rid)["usage"][0]["state"]=="unknown"
        assert http(8777,"/trace/"+rid)[0]==401
        assert http(8778,"/trace/"+rid,token)[0]==401
        assert http(8778,"/trace/"+rid,beta)[0]==404
        denied(errors.RaiseException,lambda:decision(rid,c,"lookup_command"))
        key=uuid.uuid4().hex;assert decision(rid,c,"abort_model",key)
        assert not decision(rid,c,"abort_model",key)
        assert store.task(rid)["state"]=="canceled"
        assert store.task(rid)["usage"]==parked["usage"]
        assert trace(rid)["cases"][0]["decision_id"]==key
        print("Unknown upstream outcome retained, no replay/refund; metrics and authenticated cross-cell trace checked",flush=True)

        # Simulate a late settlement after a process parked with a reservation.
        rid=submit("premature")
        lease=store.claim(uuid.uuid4().hex,90);assert lease.run_id==rid
        req=store.reserve(lease);assert req
        store.park(lease,"model_outcome_uncertain")
        c=until(lambda:case(rid));assert c[3]["usage"][0]["state"]=="pending"
        store.settle(req,"fixture-late",dict(prompt_tokens=2,completion_tokens=1,total_tokens=3))
        denied(errors.RaiseException,lambda:decision(rid,c,"abort_model"))
        c2=until(lambda:case(rid,2));assert c2[1]==2 and c2[3]["usage"][0]["state"]=="known"
        assert op.execute("SELECT count(*) FROM reconciliation_snapshots WHERE run_id=%s",(rid,)).fetchone()==(2,)
        assert decision(rid,c2,"abort_model")
        print("Late settlement creates immutable new revision; stale decision rejected",flush=True)

        project={"files":[{"path":SOURCE,"content":FIXED},{"path":TEST,"content":TEST_CONTENT}]}
        rid=submit("validate restored multiplier",project)
        fault=Fault(provider,True);parked=drive(rid,"needs_reconciliation",fault)
        assert len(fault.submissions)==1 and fault.lookups>=1
        oid=fault.submissions[0];eid=fault.observed["execution_id"]
        c=until(lambda:case(rid));assert c[2]=="command_uncertain",c[2]
        unknown=[o for o in c[3]["operations"] if o["state"]=="unknown"]
        assert len(unknown)==1 and unknown[0]["operation_id"]==oid and unknown[0]["snapshot_digest"]
        denied(errors.RaiseException,lambda:decision(rid,c,"abort_model"))
        key=uuid.uuid4().hex;assert decision(rid,c,"lookup_command",key)
        assert not decision(rid,c,"lookup_command",key)
        assert store.db.execute("SELECT state FROM harness_operations WHERE operation_id=%s",(oid,)).fetchone()==("dispatching",)
        recovery=Fault(provider,False)
        finished=drive(rid,"succeeded",recovery)
        assert not recovery.submissions and recovery.lookups>=1
        assert finished["usage"]["known_calls"]==3
        assert finished["delivery"]["bundle"]["verification"]["execution_id"]==eid
        assert finished["delivery"]["bundle"]["verification"]["operation_id"]==oid
        t=trace(rid);assert t["run"]["epoch"]>c[0]
        assert any(o["execution_id"]==eid and o["snapshot_digest"]==unknown[0]["snapshot_digest"] for o in t["operations"])
        until(lambda:store.db.execute("SELECT state FROM sandbox_resources WHERE run_id=%s",(rid,)).fetchone()==("destroyed",))
        metric('agent_reconciliation_cases{kind="command_uncertain",status="approved"} 1')
        print("Actual Docker command recovered by original ID and immutable snapshot; zero re-submit; fresh verified delivery and resource cleanup",flush=True)

if __name__=="__main__":main()
