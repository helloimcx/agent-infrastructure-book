"""Two real command cells; local protocol fixtures and deliberately synthetic grants."""
import json
import time
import uuid
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from concurrent.futures import ThreadPoolExecutor
from tenant_fixture_grants import SCOPES
from llm_http_fixture import SOURCE,TEST,BROKEN,FIXED,TEST_CONTENT
from workspace_tools import digest

BASE="http://127.0.0.1:8765"
PROJECT={"files":[{"path":SOURCE,"content":BROKEN},{"path":TEST,"content":TEST_CONTENT}]}


def request(who,path,data=None,key=None):
    headers={"Authorization":"Bearer "+SCOPES[who][3],"Content-Type":"application/json"}
    if key:headers["Idempotency-Key"]=key
    req=Request(BASE+path,headers=headers,data=None if data is None else json.dumps(data).encode())
    try:
        with urlopen(req,timeout=6) as r:
            raw=r.read().decode()
            return r.status,raw if r.headers.get("Content-Type","").startswith("text/event-stream") else json.loads(raw)
    except HTTPError as e:return e.code,json.load(e)


def submit(who,key,goal="repair multiplier",gated=False,**extra):
    return request(who,"/runs",dict(goal=goal,project=PROJECT,require_approval=gated,**extra),key)


def wait(who,rid,expected):
    deadline=time.monotonic()+150
    while time.monotonic()<deadline:
        status,t=request(who,"/runs/"+rid);assert status==200,t
        if t["state"] in ("succeeded","failed","needs_reconciliation","canceled"):
            assert t["state"]==expected,t
            if not t["sandbox"] or t["sandbox"]["state"]=="destroyed":return t
        time.sleep(.25)
    raise RuntimeError("cell run timeout")


def main():
    deadline=time.monotonic()+30
    while True:
        try:
            if request("alice","/runs/not-found")[0]==404:break
        except (URLError,TimeoutError):pass
        if time.monotonic()>=deadline:raise RuntimeError("gateway not ready")
        time.sleep(.25)
    # Two concurrent submissions compete for alpha's single outstanding slot.
    key="shared-gated-"+uuid.uuid4().hex
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies=list(pool.map(lambda who:(who,*submit(who,key,gated=True)),("alice","bob")))
    assert sorted(r[1] for r in replies)==[202,429],replies
    owner,_,t=next(r for r in replies if r[1]==202);rid=t["run_id"];other="bob" if owner=="alice" else "alice"
    status,replay=submit(owner,key,gated=True);assert status==200 and replay["run_id"]==rid
    for who in (other,"beta","other"):
        for suffix,data in (("",None),("/events",None),("/cancel",{}),("/approve",{"approval_id":t["approval_id"],"approve":True})):
            status,body=request(who,"/runs/"+rid+suffix,data);assert status==404,(who,suffix,status,body)
    assert request(owner,"/runs/"+rid+"/events")[0]==200
    assert request(owner,"/runs/"+rid+"/cancel",{})[1]["state"]=="canceled"
    # Same raw key on another scope is a distinct idempotency namespace.
    status,t2=submit(other,key,gated=True);assert status==202 and t2["run_id"]!=rid
    assert request(other,"/runs/"+t2["run_id"]+"/cancel",{})[1]["state"]=="canceled"
    assert submit("alice",uuid.uuid4().hex,gated=True,tenant="beta")[0]==400
    print("Concurrent outstanding admission: 202/429; replay OK; cross-tenant/user/project GET/SSE/approve/cancel all 404",flush=True)
    # Both cells execute simultaneously with separate immutable profiles,
    # providers, model endpoints/keys and CAS volumes.
    k="same-key-"+uuid.uuid4().hex
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies=list(pool.map(lambda who:(who,*submit(who,k)),("alice","beta")))
        assert all(r[1]==202 for r in replies),replies
        results=list(pool.map(lambda r:wait(r[0],r[2]["run_id"],"succeeded"),replies))
    a,b=results;assert a["run_id"]!=b["run_id"] and a["model_profile"]!=b["model_profile"]
    for who,t,node in (("alice",a,"node-a"),("beta",b,"node-b")):
        assert t["scope"]["tenant"]==SCOPES[who][0] and t["sandbox"]["node_id"]==node
        assert t["usage"]["reserved_calls"]==t["usage"]["known_calls"]==6
        assert t["delivery"]["status"]=="verified" and digest(t["delivery"]["bundle"])==t["delivery"]["digest"]
        assert any(f["path"]==SOURCE and f["content"]==FIXED for f in t["delivery"]["bundle"]["files"])
        assert request("beta" if who=="alice" else "alice","/runs/"+t["run_id"])[0]==404
        print("Verified cell",t["scope"]["tenant"],"profile",t["model_profile"],"node",node,"6 model calls, 2 command receipts",flush=True)
    status,t=submit("alice",uuid.uuid4().hex,goal="premature");assert status==202
    t=wait("alice",t["run_id"],"failed")
    assert t["usage"]["reserved_calls"]==0 and t["delivery"]["status"]=="not_verified"
    assert "tenant_model_quota_exhausted" in request("alice","/runs/"+t["run_id"]+"/events")[1]
    # Beta has one final lifetime request slot. Two different Runs compete
    # across replicas; one call is admitted, the other fails before HTTP.
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies=list(pool.map(lambda _:submit("beta",uuid.uuid4().hex,goal="premature"),range(2)))
        assert all(r[0]==202 for r in replies),replies
        pair=list(pool.map(lambda r:wait("beta",r[1]["run_id"],"failed"),replies))
    assert sorted(t["usage"]["reserved_calls"] for t in pair)==[0,1],pair
    print("Alpha quota exhausted independently; beta last model request admitted exactly once across two Runs",flush=True)
    return a,b


if __name__=="__main__":main()
