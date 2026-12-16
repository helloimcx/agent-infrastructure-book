"""HTTP smoke against independent, networkless executor and two Workers."""
import json
import os
import time
import uuid
from urllib.request import Request, urlopen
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
        _,body=request("/runs",{"goal":"repair demo calculator with real tests"})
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
assert task["phase"]=="done" and "version 2 passed" in task["result"],task
assert task["workspace"]["files"][0]["version"]==2,task
ops=[o for o in task["operations"] if o["tool_name"]=="workspace_test_calculator"]
results=[json.loads(o["output"]) for o in ops]
assert [(r["version"],r["status"],r["exit_code"]) for r in results]==[(1,"failed",1),(2,"passed",0)],task
assert "4/4 passed" in results[-1]["log"] and results[-1]["sha256"]==task["workspace"]["files"][0]["sha256"],task
assert len({o["execution_id"] for o in ops})==2 and all(o["state"]=="completed" for o in task["operations"]),task
assert task["usage"]["known_calls"]==5 and task["usage"]["unapplied_calls"]==0,task
status,body=request("/runs",{"goal":"repair demo calculator with real tests"})
assert status==200 and json.loads(body)["run_id"]==rid
_,events=request("/runs/"+rid+"/events")
seq=[int(x.split(": ")[1]) for x in events.splitlines() if x.startswith("id: ")]
assert seq==list(range(1,task["seq"]+1)),events
print("Real execution Compose smoke passed:",rid)
for result in results:
    print("Version",result["version"],result["sha256"],result["status"],"exit",result["exit_code"])
    print(result["log"])
