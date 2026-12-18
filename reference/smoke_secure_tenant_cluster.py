"""Stage 28 full real execution plus authorized publication/read through S3 broker."""
import json
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from tenant_fixture_grants import SCOPES
from smoke_tenant_cluster import main as tenant_smoke
from workspace_tools import digest

BASE="http://127.0.0.1:8766"


def call(scope,action,data):
    token=SCOPES[scope][3] if scope else "invalid"
    req=Request(BASE+"/artifacts/"+action,data=json.dumps(data).encode(),headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
    try:
        with urlopen(req,timeout=10) as r:return r.status,json.load(r)
    except HTTPError as e:return e.code,json.load(e)


def main():
    a,b=tenant_smoke()
    deadline=time.monotonic()+30
    while True:
        try:
            if call(None,"grant",{"run_id":a["run_id"]})[0]==401:break
        except (URLError,TimeoutError):pass
        if time.monotonic()>=deadline:raise RuntimeError("broker not ready")
        time.sleep(.25)
    for who,t in (("alice",a),("beta",b)):
        rid=t["run_id"]
        wrong=("bob","other","beta") if who=="alice" else ("alice",)
        for other in wrong:assert call(other,"grant",{"run_id":rid})[0]==404
        status,g=call(who,"grant",{"run_id":rid});assert status==200,g
        assert g["digest"]==t["delivery"]["digest"]
        status,bundle=call(who,"read",{"ticket":g["ticket"]});assert status==200 and digest(bundle)==g["digest"] and bundle==t["delivery"]["bundle"]
        for other in wrong:assert call(other,"read",{"ticket":g["ticket"]})[0]==404
        payload,sig=g["ticket"].split(".");bad=payload+"."+("A" if sig[0]!="A" else "B")+sig[1:]
        assert call(who,"read",{"ticket":bad})[0]==404
        status,again=call(who,"grant",{"run_id":rid});assert status==200 and again["digest"]==g["digest"]
        print("Authorized immutable object publication, repeat grant, digest and scope-bound redemption",who,flush=True)
    # CI configures a short TTL. Wait for the actual ticket deadline.
    time.sleep(max(0,again["expires_at"]-time.time()+1))
    assert call("beta","read",{"ticket":again["ticket"]})[0]==404
    assert call("beta","grant",{"run_id":b["run_id"],"object_key":"deliveries/alpha/anything"})[0]==400
    print("Expired/tampered/cross-scope tickets denied; raw object key input rejected",flush=True)


if __name__=="__main__":main()
