"""HTTP smoke against the real isolated project runner and two Workers."""
import json
import os
import time
import uuid
from urllib.request import Request,urlopen
from urllib.error import URLError

base="http://127.0.0.1:8765"
headers={"Authorization":"Bearer "+os.environ["AGENT_DEMO_TOKEN"],"Idempotency-Key":uuid.uuid4().hex,
         "Content-Type":"application/json"}

def request(path,data=None):
    with urlopen(Request(base+path,headers=headers,data=None if data is None else json.dumps(data).encode()),timeout=5) as r:
        return r.status,r.read().decode()

deadline=time.monotonic()+90
while True:
    try:
        _,body=request("/runs",{"goal":"repair multi-file calculator and collect report"})
        break
    except (URLError,TimeoutError):
        if time.monotonic()>=deadline: raise
        time.sleep(.5)
rid=json.loads(body)["run_id"]
while time.monotonic()<deadline:
    _,body=request("/runs/"+rid)
    task=json.loads(body)
    if task["state"]=="succeeded": break
    if task["state"] in ("failed","canceled","needs_reconciliation"): raise RuntimeError(task)
    time.sleep(.2)
else: raise RuntimeError("run timeout")
assert "report imported" in task["result"],task
files={f["path"]:f for f in task["workspace"]["files"]}
assert files["src/calculator.py"]["version"]==2 and files["src/adjustment.py"]["version"]==1,task
assert files["reports/test-results.json"]["version"]==2,task
ops=[o for o in task["operations"] if o["tool_name"]=="workspace_test_project"]
results=[json.loads(o["output"]) for o in ops]
assert [(r["status"],r["exit_code"],r["artifact_import"]["version"]) for r in results]==[("failed",1,1),("passed",0,2)],task
assert "4/4 passed" in results[-1]["log"] and files["reports/test-results.json"]["sha256"]==results[-1]["artifact"]["sha256"],task
assert results[-1]["manifest_id"]==ops[-1]["execution_input"]["manifest_id"],task
assert task["usage"]["known_calls"]==6 and len(task["operations"])==7,task
status,body=request("/runs",{"goal":"repair multi-file calculator and collect report"})
assert status==200 and json.loads(body)["run_id"]==rid
_,events=request("/runs/"+rid+"/events")
seq=[int(x.split(": ")[1]) for x in events.splitlines() if x.startswith("id: ")]
assert seq==list(range(1,task["seq"]+1)),events
print("Project Compose smoke passed:",rid)
for result in results:
    print("Manifest",result["manifest_id"],result["status"],"report version",result["artifact_import"]["version"])
    print(result["log"])
