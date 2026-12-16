"""Compose end-to-end smoke for the transactional Workspace Harness."""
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
deadline=time.monotonic()+60
while True:
    try:
        _,body=request("/runs",{"goal":"repair demo calculator"})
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
assert task["phase"]=="done" and "Python syntax check passed" in task["result"],task
assert task["workspace"]["files"][0]["version"]==2,task
assert task["workspace"]["files"][0]["content"]=="def add(a, b):\n    return a + b\n",task
assert len(task["operations"])==4 and all(op["state"]=="completed" for op in task["operations"]) and task["usage"]["known_calls"]==4,task
assert task["usage"]["unapplied_calls"]==0,task
status,body=request("/runs",{"goal":"repair demo calculator"})
assert status==200 and json.loads(body)["run_id"]==rid
_,events=request("/runs/"+rid+"/events")
seq=[int(x.split(": ")[1]) for x in events.splitlines() if x.startswith("id: ")]
assert seq==list(range(1,task["seq"]+1)),events
print("Workspace Compose smoke passed:",rid)

