import copy
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from command_observation import Receipt
from llm_command_model import LLMCommandModel,validate_endpoint
from llm_project_contract import import_project,build_delivery,editable_path,tests_digest
from llm_http_fixture import SOURCE,TEST,BROKEN,TEST_CONTENT
from project_manifest import REPORT
from workspace_tools import content_digest

PROJECT={"files":[{"path":SOURCE,"content":BROKEN},{"path":TEST,"content":TEST_CONTENT}]}


class ContractTests(unittest.TestCase):
    def test_import_and_validation(self):
        p=import_project(PROJECT)
        self.assertEqual(p,import_project({"files":PROJECT["files"][::-1]}))
        for files in ([PROJECT["files"][0]],PROJECT["files"]*2,PROJECT["files"]+[{"path":REPORT,"content":"x"}],
                      PROJECT["files"]+[{"path":"../oops","content":"x"}],PROJECT["files"]+[{"path":"src","content":"x"}]):
            with self.subTest(files=files),self.assertRaises(ValueError):import_project({"files":files})
        self.assertTrue(editable_path(SOURCE))
        for path in (TEST,REPORT,"README.md","tests/helper.py"):self.assertFalse(editable_path(path))

    def setUp(self):
        self.p=import_project(PROJECT)
        self.receipt=Receipt("a"*32,"b"*64,"completed",b"test passed",False,0,False)
        content=self.receipt.report(self.p)
        report={"path":REPORT,"content":content,"version":1,"sha256":content_digest(content)}
        self.files=sorted(self.p["files"]+[report],key=lambda f:f["path"])
        self.result=dict(self.receipt.summary(self.p),artifact_import={"ok":True,"version":1,"sha256":report["sha256"]})
    def bundle(self,files=None,result=None,receipt=None):
        return build_delivery(files or self.files,self.p,receipt or self.receipt,"op",result or self.result,self.p["manifest_id"],tests_digest(self.p["files"]))
    def test_passing_receipt(self):
        b=self.bundle();self.assertEqual(b["files"],self.p["files"]);self.assertEqual(b["verification"]["exit_code"],0)
    def test_stale_source_revision(self):
        f=copy.deepcopy(self.files);next(x for x in f if x["path"]==SOURCE)["version"]=2
        with self.assertRaises(ValueError):self.bundle(files=f)
    def test_invalid_report(self):
        r=copy.deepcopy(self.result);r["artifact_import"]["version"]=2
        with self.assertRaises(ValueError):self.bundle(result=r)
    def test_failed_receipt(self):
        with self.assertRaises(ValueError):self.bundle(receipt=Receipt("a"*32,"b"*64,"completed",b"failed",False,1,False))
    def test_test_digest_changes(self):
        with self.assertRaises(ValueError):
            build_delivery(self.files,self.p,self.receipt,"op",self.result,self.p["manifest_id"],"x")


class TransportTests(unittest.TestCase):
    def test_endpoint(self):
        for u in ("http://example.com/v1","https://user:pass@example.com","https://example.com?q=secret","https://example.com/#x"):
            with self.assertRaises(ValueError):validate_endpoint(u)
        self.assertEqual(validate_endpoint("http://127.0.0.1:8/v1"),"http://127.0.0.1:8/v1/chat/completions")

    def test_transport_usage_and_context_cap(self):
        requests=[]
        class H(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):
                requests.append((self.headers.get("Authorization"),json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                body=b'{"id":"one","usage":{"prompt_tokens":2,"completion_tokens":1,"total_tokens":3},"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"done"}}]}'
                self.send_response(200);self.end_headers();self.wfile.write(body)
        with ThreadingHTTPServer(("127.0.0.1",0),H) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                model=LLMCommandModel(f"http://127.0.0.1:{server.server_port}/v1","local-key","fixture",[],64,4096)
                ledger=[]
                history=[{"role":"user","content":"fix"}]
                reason,msg=model.complete("first_model",history,lambda *v:ledger.append(v))
                self.assertEqual(reason,"stop");self.assertEqual(ledger[0][1]["total_tokens"],3)
                self.assertEqual(requests[0][0],"Bearer local-key")
                self.assertNotIn("local-key",json.dumps(requests[0][1]))
                self.assertEqual(requests[0][1]["max_tokens"],64)
                with self.assertRaises(RuntimeError):model.complete("first_model",[{"role":"user","content":"x"*8192}],lambda *v:None)
                self.assertEqual(len(requests),1)
            finally:server.shutdown();thread.join()


if __name__=="__main__":unittest.main()
