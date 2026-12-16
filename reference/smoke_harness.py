"""Compose end-to-end smoke for the bounded multi-round scripted Harness."""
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
        _,body=request("/runs",{"goal":"inspect environment"})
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
assert task["phase"]=="done" and task["result"]=="Probe results: sandbox-ok, sandbox-ok, sandbox-ok",task
assert len(task["operations"])==3 and all(op["state"]=="completed" for op in task["operations"]) and task["usage"]["known_calls"]==3,task
assert task["usage"]["unapplied_calls"]==0,task
status,body=request("/runs",{"goal":"inspect environment"})
assert status==200 and json.loads(body)["run_id"]==rid
_,events=request("/runs/"+rid+"/events")
seq=[int(x.split(": ")[1]) for x in events.splitlines() if x.startswith("id: ")]
assert seq==list(range(1,task["seq"]+1)),events
print("Harness Compose smoke passed:",rid)

