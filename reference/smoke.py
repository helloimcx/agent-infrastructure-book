"""Exercise the running Compose API; no model or sandbox provider calls."""
import json
import os
import time
import uuid
from urllib.request import Request,urlopen
from urllib.error import URLError

BASE=os.environ.get("AGENT_SMOKE_URL","http://127.0.0.1:8765")
TOKEN=os.environ["AGENT_DEMO_TOKEN"]

def req(path,data=None,key=None,cursor=None):
    headers={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json"}
    if key: headers["Idempotency-Key"]=key
    if cursor is not None: headers["Last-Event-ID"]=str(cursor)
    with urlopen(Request(BASE+path,headers=headers,data=None if data is None else json.dumps(data).encode()),timeout=5) as response:
        body=response.read().decode()
        return response.status,body if path.endswith("/events") else json.loads(body)

deadline=time.monotonic()+45
# Same key across startup retries; never create a second logical task.
key=uuid.uuid4().hex
while True:
    try:
        _,run=req("/runs",{"goal":"one two three"},key)
        break
    except (URLError,TimeoutError):
        if time.monotonic()>=deadline: raise
        time.sleep(.5)
rid=run["run_id"]
while time.monotonic()<deadline:
    _,task=req("/runs/"+rid)
    if task["state"]=="succeeded": break
    if task["state"] in ("failed","canceled"): raise RuntimeError(task["state"])
    time.sleep(.2)
else: raise RuntimeError("worker did not complete")
assert task["result"]=="words=3",task
status,duplicate=req("/runs",{"goal":"one two three"},key)
assert status==200 and duplicate["run_id"]==rid
_,events=req("/runs/"+rid+"/events",cursor=0)
assert [x for x in events.splitlines() if x.startswith("id:")]==["id: 1","id: 2","id: 3","id: 4"],events
print("Compose smoke passed:",rid)
