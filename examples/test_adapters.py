import json
import tempfile
import threading
import unittest
from pathlib import Path
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from agent_server import AgentStore, run_once
from model_adapter import ChatAdapter
from minimal_harness import HarnessError
from sandbox_adapter import E2BAdapter

class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.requests=[]
        self.replies=[]
        outer=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path,self.headers.get("Authorization"),body))
                data=json.dumps(outer.replies.pop(0)).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.adapter=ChatAdapter("http://127.0.0.1:%d/v1"%self.server.server_port,"test-key","test-model")

    def close_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def reply(self,reason,**message):
        self.replies.append({"choices":[{"finish_reason":reason,"message":{"role":"assistant",**message}}]})

    def test_actual_http_tool_roundtrip(self):
        self.reply("tool_calls",content=None,tool_calls=[{"id":"call-1","type":"function",
             "function":{"name":"analyze","arguments":'{"text":"a b"}'}}])
        self.reply("stop",content="Two words.")
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"agent.db"
            with closing(AgentStore(path)) as store:
                run,_=store.submit_task("key","a b")
            run_once(path,"worker",ttl=90,model_adapter=self.adapter)
            with closing(AgentStore(path)) as store:
                self.assertEqual(store.task(run)["result"],"Two words.")
        self.assertEqual(self.requests[0][:2],("/v1/chat/completions","Bearer test-key"))
        self.assertEqual(self.requests[1][2]["messages"][-1],
                         {"role":"tool","tool_call_id":"call-1","content":"words=2"})

    def test_truncated_output_rejected(self):
        self.reply("length",content="partial")
        with self.assertRaises(HarnessError):
            self.adapter([{"role":"user","text":"x"}])

    def test_unknown_tool_rejected(self):
        self.reply("tool_calls",tool_calls=[{"id":"x","type":"function",
            "function":{"name":"shell","arguments":"{}"}}])
        with self.assertRaises(HarnessError):
            self.adapter([{"role":"user","text":"x"}])

    def test_invalid_endpoint(self):
        with self.assertRaises(ValueError):
            ChatAdapter("http://example.com/v1","key","model")

class SandboxTests(unittest.TestCase):
    def test_cleanup_after_success(self):
        calls=[]
        def factory(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(sandbox_id="s1",commands=SimpleNamespace(
                run=lambda command,**kw:SimpleNamespace(stdout="sandbox-ok",exit_code=0)),
                kill=lambda:calls.append("kill"))
        self.assertEqual(E2BAdapter(factory).smoke().environment_id,"s1")
        self.assertEqual(calls,[{"timeout":60},"kill"])

    def test_cleanup_after_failure(self):
        calls=[]
        def fail(*a,**kw):
            raise RuntimeError("injected")
        def factory(**kwargs):
            return SimpleNamespace(commands=SimpleNamespace(run=fail),kill=lambda:calls.append("kill"))
        with self.assertRaises(RuntimeError):
            E2BAdapter(factory).smoke()
        self.assertEqual(calls,["kill"])
