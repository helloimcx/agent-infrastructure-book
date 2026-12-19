"""CI-only synthetic integration. Stop workers before reserving fixture calls."""
import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing,contextmanager
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from psycopg import errors
from psycopg.types.json import Jsonb
from identity_db import change_generation
from model_secret_broker import SecretBroker,hash_token
from model_proxy_client import reservation_claim
from pg_store import open_db
from secure_cell_db import scoped_dsn,load_secure_cell,assert_login
from tenant_command_store import TenantCommandStore
from tenant_contract import Principal
from smoke_tenant_cluster import PROJECT

A="http://127.0.0.1:8767";B="http://127.0.0.1:8768"
BOOT=os.environ["AGENT_WORKLOAD_BOOTSTRAP"]
OTHER=os.environ["AGENT_TEST_B_BOOTSTRAP"]
KEY=os.environ["AGENT_TEST_PROVIDER_KEY"]  # synthetic; ephemeral CI runner only


def call(base,path,body,bootstrap=BOOT):
    req=Request(base+path,data=json.dumps(body).encode(),headers={"Content-Type":"application/json","Authorization":"Bearer "+bootstrap})
    try:
        with urlopen(req,timeout=30) as r:code,raw=r.status,r.read()
    except HTTPError as e:code,raw=e.code,e.read()
    assert KEY.encode() not in raw and BOOT.encode() not in raw and OTHER.encode() not in raw
    return code,json.loads(raw)


def grant(claim):
    code,g=call(A,"/identity/grant",claim);assert code==200,g
    return g["capability"]


def redeem(cap,base=A,bootstrap=BOOT):
    return call(base,"/model/complete",{"capability":cap},bootstrap)


def raises(kind,fn):
    try:fn()
    except kind:return
    raise AssertionError(f"expected {kind}")


def main():
    runtime=os.environ["AGENT_PG_DSN"]
    model=scoped_dsn(runtime,"alpha","model",os.environ["AGENT_TEST_MODEL_PASSWORD"])
    admin=scoped_dsn(runtime,"alpha","identity",os.environ["AGENT_TEST_IDENTITY_PASSWORD"])
    cell,_,profile=load_secure_cell(runtime,"alpha")
    with closing(TenantCommandStore(runtime,cell,profile)) as store,closing(open_db(model,cell.schema)) as mdb,closing(open_db(admin,cell.schema)) as adb:
        assert_login(mdb,"alpha","model");assert_login(adb,"alpha","identity")
        # Successful real Docker + HTTP model smoke ran before this test.
        ready=mdb.execute("SELECT count(*) FROM model_capabilities WHERE state='returned'").fetchone()[0]
        assert ready==9,ready
        assert mdb.execute("SELECT count(*) FROM model_capabilities WHERE state!='returned'").fetchone()==(0,)
        assert adb.execute("SELECT count(*) FROM model_capabilities").fetchone()==(9,)
        for db,sql in (
            (store.db,"SELECT * FROM model_capabilities"),
            (store.db,"UPDATE model_identity_policy SET enabled=false"),
            (mdb,"UPDATE model_identity_policy SET enabled=false"),
            (mdb,"UPDATE usage_ledger SET state='known'"),
            (mdb,"SELECT * FROM workspace_revisions"),
            (mdb,"SELECT * FROM agent_tenant_beta.checkpoints"),
            (adb,"SELECT * FROM checkpoints"),
            (adb,"UPDATE model_capabilities SET state='issued'"),
            (adb,"SELECT * FROM agent_tenant_beta.model_identity_policy")):
            raises(errors.InsufficientPrivilege,lambda:db.execute(sql))
        print("Dedicated model and operator PostgreSQL permissions verified; 9 alpha deliveries traced to one-use capabilities",flush=True)

        @contextmanager
        def reserved(goal="premature"):
            # CI workers are stopped. Terminal cleanup is fixture-only, never a public API.
            rid,created=store.submit_owned(Principal("alpha","alice","repo"),uuid.uuid4().hex,goal,False,PROJECT)
            assert created
            lease=store.claim(uuid.uuid4().hex,90);assert lease.run_id==rid
            request_id=store.reserve(lease);assert request_id
            try:yield lease,request_id,reservation_claim(lease,request_id)
            finally:
                store.settle(request_id,None,None)
                with store.db.transaction():store._finish(rid,lease.epoch,"failed","fixture cleanup")
        def state(req):
            return mdb.execute("SELECT state FROM model_capabilities WHERE request_id=%s",(req,)).fetchone()

        assert call(A,"/identity/grant",{},"invalid")[0]==401
        with reserved() as (lease,req,claim):
            assert call(A,"/identity/grant",dict(claim,model="evil"))[0]==400
            assert call(A,"/identity/grant",dict(claim,worker="0"*32))[0]==403
            assert call(B,"/identity/grant",claim,BOOT)[0]==401
            assert call(B,"/identity/grant",claim,OTHER)[0]==403
            cap=grant(claim)
            assert mdb.execute("SELECT token_digest FROM model_capabilities WHERE request_id=%s",(req,)).fetchone()==(hash_token(cap),)
            assert call(A,"/identity/grant",claim)[0]==403
            assert redeem(cap,B,OTHER)[0]==403 and redeem(cap,A,OTHER)[0]==401
            assert call(A,"/model/complete",{"capability":cap,"messages":[]})[0]==400
            with ThreadPoolExecutor(max_workers=2) as pool:
                pair=list(pool.map(lambda _:redeem(cap),range(2)))
            assert sorted(x[0] for x in pair)==[200,403],pair
            assert state(req)==("returned",) and redeem(cap)[0]==403
        print("Concurrent consume, replay, arbitrary payload and cross-cell forgery denied",flush=True)

        with reserved() as (_,req,claim):
            cap=grant(claim)
            deadline=time.monotonic()+15
            while mdb.execute("SELECT expires_at>clock_timestamp() FROM model_capabilities WHERE request_id=%s",(req,)).fetchone()[0]:
                assert time.monotonic()<deadline;time.sleep(.2)
            assert redeem(cap)[0]==403 and call(A,"/identity/grant",claim)[0]==403 and state(req)==("issued",)
        with reserved() as (_,req,claim):
            cap=grant(claim)
            generation,enabled=change_generation(admin,"alpha")
            assert generation==2 and enabled and redeem(cap)[0]==403
        with reserved() as (_,req,claim):
            assert change_generation(admin,"alpha",False)==(3,False)
            assert call(A,"/identity/grant",claim)[0]==403
            assert change_generation(admin,"alpha",True)==(4,True)
            cap=grant(claim);assert redeem(cap)[0]==200
        with reserved() as (lease,req,claim):
            cap=grant(claim)
            store.db.execute("UPDATE runs SET epoch=epoch+1 WHERE id=%s",(lease.run_id,))
            assert redeem(cap)[0]==403
        with reserved() as (lease,req,claim):
            cap=grant(claim)
            store.db.execute("UPDATE checkpoints SET history=%s WHERE run_id=%s",(Jsonb([{"role":"user","content":"changed"}]),lease.run_id))
            assert redeem(cap)[0]==403
        with reserved() as (lease,req,claim):
            cap=grant(claim);store.cancel(lease.run_id);assert redeem(cap)[0]==403
        print("Expiry, rotation, disable/enable, stale epoch, changed checkpoint, and canceled Run fenced",flush=True)
        with reserved("echo-secret") as (_,req,claim):
            cap=grant(claim);assert redeem(cap)[0]==503 and state(req)==("unusable",)
        class Injected(Exception):pass
        for point in ("consumed","returned"):
            with reserved() as (_,req,claim):
                cap=grant(claim)
                def hook(actual):
                    if actual==point:raise Injected()
                b=SecretBroker(model,"alpha",hash_token(BOOT),KEY,ttl=8,hook=hook)
                raises(Injected,lambda:b.redeem(cap))
                assert state(req)==("consumed",) and redeem(cap)[0]==403
        assert adb.execute("SELECT generation,enabled FROM model_identity_audit ORDER BY generation").fetchall()==[(1,True),(2,True),(3,False),(4,True)]
        print("Provider secret echo rejected; crash before/after upstream effect cannot redispatch; generation audit persisted",flush=True)


if __name__=="__main__":main()
