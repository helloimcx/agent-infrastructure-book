"""Local deterministic HTTP protocol fixture, NOT a real language model."""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

SOURCE="src/multiplier.py"
TEST="tests/test_multiplier.py"
BROKEN="def multiply(a,b):\n    return a+b\n"
FIXED="def multiply(a,b):\n    return a*b\n"
TEST_CONTENT="""import unittest
from src.multiplier import multiply
class TestMultiply(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(multiply(2,3),6)
        self.assertEqual(multiply(-2,4),-8)
"""


def reply(data):
    history=data["messages"][1:]
    goal=history[0]["content"];rounds=sum(m["role"]=="assistant" for m in history)
    results=[json.loads(m["content"]) for m in history if m["role"]=="tool"]
    assert {t["function"]["name"] for t in data["tools"]}=={"workspace_manifest","workspace_read","workspace_write","workspace_check_python","workspace_run_command"}
    assert data["stream"] is False and data["model"]==os.getenv("AGENT_FIXTURE_MODEL","local-fixture")
    def call(name,**args):
        return {"id":f"r{rounds}-{name}"+("-"+args["path"] if "path" in args else ""),
                "type":"function","function":{"name":name,"arguments":json.dumps(args)}}
    def batch(*calls):return "tool_calls",{"role":"assistant","content":None,"tool_calls":list(calls)}
    def answer():return "stop",{"role":"assistant","content":"Task completed successfully."}
    def command(mid):return batch(call("workspace_run_command",expected_manifest_id=mid,command="python-unittest",timeout=15))
    if goal=="echo-secret":
        return "stop",{"role":"assistant","content":os.environ["AGENT_FIXTURE_TOKEN"]}
    if goal in ("premature","unknown-usage"):return answer()
    if goal=="protected-test":
        if rounds==0:return batch(call("workspace_write",path=TEST,expected_version=1,content=""))
        assert results[-1]["error"]=="read_only_project_path";return answer()
    if rounds==0:return batch(call("workspace_manifest"),call("workspace_read",path=SOURCE),call("workspace_read",path=TEST))
    if goal=="validate restored multiplier":
        if rounds==1:
            assert results[-2]["content"]==FIXED and results[-1]["content"]==TEST_CONTENT
            assert results[-2]["version"]==1
            return command(results[-3]["manifest_id"])
        assert rounds==2 and results[-1]["status"]=="passed"
        return answer()
    if rounds==1:
        assert results[-2]["content"]==BROKEN and results[-1]["content"]==TEST_CONTENT
        return command(results[-3]["manifest_id"])
    if rounds==2:
        assert results[-1]["status"]=="failed"
        return batch(call("workspace_write",path=SOURCE,expected_version=1,content=FIXED))
    if rounds==3:
        assert results[-1]["ok"]
        return batch(call("workspace_manifest"))
    if rounds==4:return command(results[-1]["manifest_id"])
    if rounds==5:
        assert results[-1]["status"]=="passed"
        if goal=="edit-after-pass":return batch(call("workspace_write",path=SOURCE,expected_version=2,content=BROKEN))
        return answer()
    assert goal=="edit-after-pass" and results[-1]["ok"]
    return answer()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def do_POST(self):
        if self.path!="/v1/chat/completions" or self.headers.get("Authorization")!="Bearer "+os.environ.get("AGENT_FIXTURE_TOKEN","ci-model-token"):
            self.send_error(401);return
        try:
            n=int(self.headers["Content-Length"]);assert 0<n<=262144
            raw=self.rfile.read(n);assert os.getenv("AGENT_FIXTURE_TOKEN","ci-model-token").encode("ascii") not in raw
            data=json.loads(raw);reason,msg=reply(data)
            response={"id":"fixture-response","choices":[{"finish_reason":reason,"message":msg}],
                      "usage":{"prompt_tokens":23,"completion_tokens":7,"total_tokens":30}}
            if data["messages"][1]["content"]=="unknown-usage":response.pop("usage")
            body=json.dumps(response).encode()
        except Exception:
            self.send_error(400);return
        self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--port",type=int,default=8791);a=p.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",a.port),Handler) as s:s.serve_forever()
