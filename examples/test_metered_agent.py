import json
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request,urlopen

from agent_server import AgentStore,make_server
from metered_agent import Profile,MeteredStore,BudgetExceeded,run_metered_once
from model_adapter import ChatAdapter
from persistent_runtime import LostLease

class MeteredTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"metered.db"
        self.now=100
        self.requests=[]
        self.responses=[]
        outer=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                outer.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                body=json.dumps(outer.responses.pop(0)).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join,5)
        self.addCleanup(self.server.shutdown)
        self.profile=Profile("http://127.0.0.1:%d/v1"%self.server.server_port,"test-model","test-account",3,100)
        self.store=MeteredStore(self.path,self.profile,lambda:self.now)
        self.addCleanup(self.store.close)
        self.rid=self.store.submit_task("key","one two")[0]
        self.adapter=ChatAdapter(self.profile.base_url,"fixture-key",self.profile.model)

    def response(self,reason="stop",usage=True):
        msg={"role":"assistant","content":"done"}
        if reason=="tool_calls":
            msg={"role":"assistant","content":None,"tool_calls":[
                {"id":"tool-1","type":"function","function":{"name":"analyze","arguments":'{"text":"one two"}'}}]}
        data={"id":"response-"+str(len(self.responses)),"choices":[{"finish_reason":reason,"message":msg}]}
        if usage: data["usage"]={"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}
        self.responses.append(data)

    def test_http_usage_and_tool_id(self):
        self.response("tool_calls")
        self.response()
        run_metered_once(self.store,"a",self.adapter)
        task=self.store.task(self.rid)
        self.assertEqual((task["state"],task["model_profile"]),("succeeded",self.profile.version))
        self.assertEqual(task["usage"],{"reserved_calls":2,"known_calls":2,"unknown_calls":0,"pending_calls":0,"reported_total_tokens":10})
        self.assertEqual(self.requests[1]["messages"][-1]["tool_call_id"],"tool-1")
        self.assertEqual(self.requests[1]["messages"][-1]["content"],"words=2")
        self.assertNotIn("fixture-key",self.path.read_bytes().decode("utf-8",errors="ignore"))

    def test_missing_usage_blocks_next_request(self):
        self.response("tool_calls",usage=False)
        run_metered_once(self.store,"a",self.adapter)
        task=self.store.task(self.rid)
        self.assertEqual((task["state"],task["usage"]["unknown_calls"],len(self.requests)),("failed",1,1))
        self.assertIn("model_budget_blocked",[x[1] for x in self.store.events(self.rid)])

    def test_invalid_model_output_keeps_known_usage(self):
        self.response("length")
        run_metered_once(self.store,"a",self.adapter)
        task=self.store.task(self.rid)
        self.assertEqual((task["state"],task["usage"]["reported_total_tokens"]),("failed",5))

    def test_profile_mismatch_and_store_isolation(self):
        for profile in (replace(self.profile,model="other"),replace(self.profile,credential_ref="other"),
                        replace(self.profile,max_calls=2)):
            with self.assertRaises(ValueError): MeteredStore(self.path,profile)
        with self.assertRaises(ValueError): AgentStore(self.path)
        wrong=ChatAdapter(self.profile.base_url,"fixture-key","other")
        with self.assertRaises(ValueError): run_metered_once(self.store,"a",wrong)
        self.assertEqual(self.requests,[])
        self.assertEqual(self.store.task(self.rid)["state"],"queued")

    def test_takeover_retains_pending_and_accepts_late_accounting(self):
        old=self.store.claim("a",10)
        request_id=self.store.reserve(old)
        self.now=110
        new=self.store.claim("b",10)
        with self.assertRaises(LostLease): self.store.reserve(old)
        with self.assertRaises(BudgetExceeded): self.store.reserve(new)
        self.store.settle(request_id,"late",{"prompt_tokens":4,"completion_tokens":1,"total_tokens":5})
        self.store.settle(request_id,None,None)
        self.assertEqual(self.store.summary(self.rid)["known_calls"],1)
        self.assertTrue(self.store.reserve(new))
        with self.assertRaises(LostLease): self.store.finish_task(old,"stale")

    def test_cumulative_request_limit_across_attempts(self):
        old=self.store.claim("a",10)
        for _ in range(2):
            req=self.store.reserve(old)
            self.store.settle(req,None,{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2})
        self.now=110
        new=self.store.claim("b",10)
        req=self.store.reserve(new)
        self.store.settle(req,None,{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2})
        with self.assertRaises(BudgetExceeded): self.store.reserve(new)

    def test_reported_threshold_is_preflight_not_hard_limit(self):
        profile=replace(self.profile,reported_token_limit=4)
        with closing(MeteredStore(Path(self.tmp.name)/"small.db",profile,lambda:self.now)) as store:
            rid=store.submit_task("key","one two")[0]
            self.response("tool_calls")
            run_metered_once(store,"a",self.adapter)
            task=store.task(rid)
            self.assertEqual((task["state"],task["usage"]["reported_total_tokens"],len(self.requests)),("failed",5,1))

    def test_http_task_exposes_usage(self):
        self.response()
        run_metered_once(self.store,"a",self.adapter)
        server=make_server(self.path,"token",0,store_factory=lambda path:MeteredStore(path,self.profile))
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            req=Request("http://127.0.0.1:%d/runs/%s"%(server.server_port,self.rid),
                        headers={"Authorization":"Bearer token"})
            with urlopen(req,timeout=5) as response:
                task=json.load(response)
            self.assertEqual(task["usage"]["known_calls"],1)
            self.assertEqual(task["model_profile"],self.profile.version)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
