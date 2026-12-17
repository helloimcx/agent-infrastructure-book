"""HTTP Run -> PostgreSQL scheduler -> Docker command -> report -> destroy."""
import base64
import json
import os
import time
import uuid
from urllib.request import Request,urlopen
from urllib.error import URLError

TOKEN=os.environ["AGENT_DEMO_TOKEN"]
BASE="http://127.0.0.1:8765"
EXPECTED=os.getenv("AGENT_EXPECT_NODE")
TOOL="workspace_run_command"

def request(path,data=None,key=None):
    headers={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json"}
    if key:headers["Idempotency-Key"]=key
    with urlopen(Request(BASE+path,headers=headers,data=None if data is None else json.dumps(data).encode()),timeout=5) as r:return r.status,r.read().decode()

keys=[uuid.uuid4().hex for _ in range(1 if EXPECTED else 2)]
deadline=time.monotonic()+150
runs=[]
for key in keys:
    while True:
        try:_,body=request("/runs",{"goal":"repair multi-file calculator in Docker"},key);runs.append(json.loads(body)["run_id"]);break
        except (URLError,TimeoutError):
            if time.monotonic()>=deadline:raise
            time.sleep(.25)
prefixes={}
while time.monotonic()<deadline:
    tasks=[json.loads(request("/runs/"+rid)[1]) for rid in runs]
    for t in tasks:
        for o in t["operations"]:
            receipt=o.get("command_receipt")
            if not receipt:continue
            raw=base64.b64decode(receipt["log_b64"],validate=True);key=(t["run_id"],receipt["execution_id"])
            old=prefixes.get(key,b"");assert raw.startswith(old),receipt
            assert receipt["next_offset"]==len(raw)
            if len(raw)>len(old):
                print("output cursor",t["run_id"],receipt["execution_id"],len(old),"->",len(raw),"state",receipt["provider_state"],flush=True)
                prefixes[key]=raw
        if t["state"] in ("failed","canceled","needs_reconciliation"):raise RuntimeError(t)
    if all(t["state"]=="succeeded" and (t["sandbox"] or {}).get("state")=="destroyed" for t in tasks):break
    time.sleep(.2)
else:raise RuntimeError("command cluster smoke expired")
assert {t["sandbox"]["node_id"] for t in tasks}==({EXPECTED} if EXPECTED else {"node-a","node-b"}),tasks
container_ids=set()
for t,key in zip(tasks,keys):
    assert "Docker command repair verified:" in t["result"],t
    ops=[o for o in t["operations"] if o["tool_name"]==TOOL]
    results=[json.loads(o["output"]) for o in ops]
    assert [(x["status"],x["artifact_import"]["version"]) for x in results]==[("failed",1),("passed",2)],t
    files={f["path"]:f for f in t["workspace"]["files"]}
    assert files["src/calculator.py"]["version"]==2 and files["reports/test-results.json"]["version"]==2,t
    report=json.loads(files["reports/test-results.json"]["content"])
    assert report["status"]=="passed" and report["container_id"]==ops[-1]["command_receipt"]["container_id"]
    for o in ops:
        r=o["command_receipt"];assert r["provider_state"]=="completed" and r["container_id"]
        assert b"running composed tests" in base64.b64decode(r["log_b64"]),r
        assert r["container_id"] not in container_ids;container_ids.add(r["container_id"])
    assert all(o["execution_input"]["command"]=="python-unittest" for o in ops),ops
    assert ops[0]["execution_input"]["digest"]!=ops[1]["execution_input"]["digest"]
    status,body=request("/runs",{"goal":"repair multi-file calculator in Docker"},key)
    assert status==200 and json.loads(body)["run_id"]==t["run_id"]
    _,events=request("/runs/"+t["run_id"]+"/events")
    seq=[int(x.split(": ")[1]) for x in events.splitlines() if x.startswith("id: ")]
    assert seq==list(range(1,t["seq"]+1)),events
    print("Command Run",t["run_id"],"node",t["sandbox"]["node_id"],"containers",*[o["command_receipt"]["container_id"] for o in ops],"destroyed; report v2",flush=True)
print("All command Runs verified, reports durable and resources reclaimed")
