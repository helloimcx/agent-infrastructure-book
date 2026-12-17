"""HTTP model fixture plus actual PG/Docker execution. No external LLM."""
import json
import os
import time
import uuid
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from llm_http_fixture import SOURCE,TEST,BROKEN,FIXED,TEST_CONTENT
from workspace_tools import digest
from llm_project_contract import import_project

BASE="http://127.0.0.1:8765"
TOKEN=os.environ["AGENT_DEMO_TOKEN"]
project={"files":[{"path":SOURCE,"content":BROKEN},{"path":TEST,"content":TEST_CONTENT}]}


def request(path,data=None,key=None):
    headers={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json"}
    if key:headers["Idempotency-Key"]=key
    req=Request(BASE+path,headers=headers,data=None if data is None else json.dumps(data).encode())
    try:
        with urlopen(req,timeout=5) as r:return r.status,json.load(r)
    except HTTPError as e:return e.code,json.load(e)


def submit(goal,project=project,key=None):
    return request("/runs",{"goal":goal,"project":project},key or uuid.uuid4().hex)


def wait(rid,target):
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        status,t=request("/runs/"+rid)
        assert status==200,t
        if t["state"] in ("succeeded","failed","needs_reconciliation","canceled"):
            assert t["state"]==target,t
            if not t["sandbox"] or t["sandbox"]["state"]=="destroyed" or target=="needs_reconciliation":return t
        time.sleep(.3)
    raise RuntimeError("run timeout")


def main():
    key=uuid.uuid4().hex
    status,t=submit("repair multiplier",key=key);assert status==202,t
    rid=t["run_id"]
    status,replay=submit("repair multiplier",{"files":project["files"][::-1]},key);assert status==200 and replay["run_id"]==rid
    status,_=submit("repair multiplier",{"files":[{"path":SOURCE,"content":FIXED},project["files"][1]]},key);assert status==409
    status,_=submit("invalid",{"files":[project["files"][0]]});assert status==400
    t=wait(rid,"succeeded");d=t["delivery"];b=d["bundle"]
    assert d["status"]=="verified" and digest(b)==d["digest"]
    assert b["initial_manifest_id"]==import_project(project)["manifest_id"]
    files={f["path"]:f for f in b["files"]}
    assert files[SOURCE]["content"]==FIXED and files[SOURCE]["version"]==2 and files[TEST]["content"]==TEST_CONTENT and files[TEST]["version"]==1
    ops=[o for o in t["operations"] if o["tool_name"]=="workspace_run_command"]
    assert [json.loads(o["output"])["status"] for o in ops]==["failed","passed"],t
    assert b["verification"]["container_id"]==ops[-1]["command_receipt"]["container_id"]
    assert b["verified_manifest_id"]==ops[-1]["execution_input"]["manifest_id"]
    assert t["usage"]["reserved_calls"]==t["usage"]["known_calls"]==6 and t["usage"]["reported_total_tokens"]==180,t
    print("Verified repair: 6 HTTP model calls, two real Docker receipts, current project delivery",flush=True)
    for goal,target in (("premature","failed"),("protected-test","failed"),("edit-after-pass","failed"),("unknown-usage","needs_reconciliation")):
        status,t=submit(goal);assert status==202,t
        t=wait(t["run_id"],target)
        assert t["delivery"]=={"status":"not_verified"},t
        if goal=="protected-test":
            assert json.loads(t["operations"][0]["output"])["error"]=="read_only_project_path"
        if goal=="edit-after-pass":
            assert [json.loads(o["output"])["status"] for o in t["operations"] if o["tool_name"]=="workspace_run_command"]==["failed","passed"]
        if goal=="unknown-usage":
            assert t["usage"]["unknown_calls"]==1 and not t["operations"]
        print(goal,"->",target,"; delivery not verified",flush=True)


if __name__=="__main__":main()
