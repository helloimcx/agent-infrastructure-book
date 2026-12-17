"""HTTP/SSE smoke: two concurrent Runs, independent sandbox identities and cleanup."""
import json
import os
import time
import uuid
from urllib.request import Request,urlopen
from urllib.error import URLError

BASE="http://127.0.0.1:8765"
TOKEN=os.environ["AGENT_DEMO_TOKEN"]

def request(path,data=None,key=None):
    headers={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json"}
    if key: headers["Idempotency-Key"]=key
    with urlopen(Request(BASE+path,headers=headers,data=None if data is None else json.dumps(data).encode()),timeout=5) as r:
        return r.status,r.read().decode()

deadline=time.monotonic()+120
expected=os.getenv("AGENT_EXPECT_NODE")
keys=[uuid.uuid4().hex for _ in range(1 if expected else 2)]
runs=[]
for key in keys:
    while True:
        try:
            _,body=request("/runs",{"goal":"repair multi-file calculator"},key);runs.append(json.loads(body)["run_id"]);break
        except (URLError,TimeoutError):
            if time.monotonic()>=deadline: raise
            time.sleep(.3)
while time.monotonic()<deadline:
    tasks=[json.loads(request("/runs/"+rid)[1]) for rid in runs]
    if any(t["state"] in ("failed","canceled","needs_reconciliation") for t in tasks): raise RuntimeError(tasks)
    if all(t["state"]=="succeeded" and (t["sandbox"] or {}).get("state")=="destroyed" for t in tasks): break
    time.sleep(.2)
else: raise RuntimeError("managed smoke timeout")
assert len({t["sandbox"]["resource_id"] for t in tasks})==len(tasks),tasks
assert len({t["sandbox"]["identity"] for t in tasks})==len(tasks),tasks
assert {t["sandbox"]["node_id"] for t in tasks}==({expected} if expected else {"node-a","node-b"}),tasks
assert len({t["sandbox"]["provider_id"] for t in tasks})==len(tasks),tasks
for t,key in zip(tasks,keys):
    assert "report imported" in t["result"],t
    files={f["path"]:f for f in t["workspace"]["files"]}
    assert files["src/calculator.py"]["version"]==2 and files["reports/test-results.json"]["version"]==2,t
    ops=[o for o in t["operations"] if o["tool_name"]=="workspace_test_project"]
    results=[json.loads(o["output"]) for o in ops]
    assert [(r["status"],r["artifact_import"]["version"]) for r in results]==[("failed",1),("passed",2)],t
    assert "4/4 passed" in results[-1]["log"],t
    status,body=request("/runs",{"goal":"repair multi-file calculator"},key)
    assert status==200 and json.loads(body)["run_id"]==t["run_id"]
    _,events=request("/runs/"+t["run_id"]+"/events")
    seq=[int(x.split(": ")[1]) for x in events.splitlines() if x.startswith("id: ")]
    assert seq==list(range(1,t["seq"]+1)),events
    print("Managed Run",t["run_id"],"resource",t["sandbox"]["resource_id"],"node",t["sandbox"]["node_id"],"provider",t["sandbox"]["provider_id"],"destroyed; report v2")
    print(results[0]["log"].strip());print(results[1]["log"].strip())
print("Cluster Runs completed on expected nodes and reclaimed")
