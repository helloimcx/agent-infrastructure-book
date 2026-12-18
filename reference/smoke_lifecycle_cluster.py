"""Real fresh Run restore, ownership, replay and fresh command evidence."""
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError
from smoke_tenant_cluster import request,submit,wait,PROJECT
from smoke_secure_tenant_cluster import call
from llm_http_fixture import SOURCE,FIXED,TEST,TEST_CONTENT
from workspace_tools import digest


def main():
    deadline=time.monotonic()+45
    while True:
        try:
            if request("alice","/runs/not-found")[0]==404 and call(None,"grant",{"run_id":"0"*32})[0]==401:break
        except (URLError,TimeoutError):pass
        if time.monotonic()>=deadline:raise RuntimeError("services not ready")
        time.sleep(.25)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies=list(pool.map(lambda w:(w,*submit(w,uuid.uuid4().hex)),("alice","beta")))
        assert all(r[1]==202 for r in replies),replies
        a,b=list(pool.map(lambda r:wait(r[0],r[2]["run_id"],"succeeded"),replies))
    parent=a["run_id"];key=uuid.uuid4().hex
    data={"goal":"validate restored multiplier","resume_from":parent}
    for w in ("bob","other","beta"):
        assert request(w,"/runs",data,key)[0]==400
    assert request("alice","/runs",dict(data,project=PROJECT),key)[0]==400
    assert request("alice","/runs",dict(data,resume_from="0"*32),key)[0]==400
    code,child=request("alice","/runs",data,key);assert code==202,child
    rid=child["run_id"];assert rid!=parent
    assert child["restore_lineage"]=={"source_run_id":parent,"source_digest":a["delivery"]["digest"]}
    status,again=request("alice","/runs",data,key);assert status==200 and again["run_id"]==rid
    fixed={"files":[{"path":SOURCE,"content":FIXED},{"path":TEST,"content":TEST_CONTENT}]}
    assert request("alice","/runs",{"goal":data["goal"],"project":fixed},key)[0]==409
    child=wait("alice",rid,"succeeded")
    assert child["usage"]["known_calls"]==3
    bundle=child["delivery"]["bundle"]
    assert child["delivery"]["digest"]==digest(bundle)
    assert bundle["verification"]["container_id"]!=a["delivery"]["bundle"]["verification"]["container_id"]
    assert sorted((f["path"],f["content"],f["version"]) for f in bundle["files"])==sorted([(SOURCE,FIXED,1),(TEST,TEST_CONTENT,1)])
    assert request("alice","/runs",dict(data,resume_from=rid),key)[0]==409
    assert request("alice","/runs/"+parent)[1]["delivery"]==a["delivery"]
    assert call("beta","grant",{"run_id":parent})[0]==404
    print("Verified restored project with fresh receipt, immutable lineage, scope denial and idempotency conflicts",flush=True)


if __name__=="__main__":main()
