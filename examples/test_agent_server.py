import json
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from agent_server import AgentStore, make_server, run_once
from persistent_runtime import LostLease

class AgentServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"agent.db"
        self.server = make_server(self.path,"test-token",0)
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def request(self,path,goal=None,key="key",token="test-token",cursor=None):
        headers = {"Authorization":"Bearer "+token}
        if cursor is not None:
            headers["Last-Event-ID"]=str(cursor)
        data = None
        if goal is not None:
            data = json.dumps({"goal":goal}).encode()
            headers.update({"Content-Type":"application/json","Idempotency-Key":key})
        req = Request("http://127.0.0.1:%d%s"%(self.server.server_port,path),
                      headers=headers,data=data)
        try:
            response = urlopen(req,timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            content = response.read().decode()
            if response.headers.get("Content-Type","").startswith("application/json"):
                content = json.loads(content)
            return response.status,content

    def submit(self,goal="repair the test"):
        status,data = self.request("/runs",goal)
        self.assertEqual(status,202)
        return data["run_id"]

    def test_submit_execute_result(self):
        run = self.submit()
        self.assertTrue(run_once(self.path,"worker"))
        status,data = self.request("/runs/"+run)
        self.assertEqual((status,data["state"],data["result"]),(200,"succeeded","words=3"))

    def test_idempotency_and_conflict(self):
        run = self.submit()
        status,data = self.request("/runs","repair the test")
        self.assertEqual((status,data["run_id"]),(200,run))
        self.assertEqual(self.request("/runs","different")[0],409)

    def test_auth_and_validation(self):
        self.assertEqual(self.request("/runs","goal",token="bad")[0],401)
        self.assertEqual(self.request("/runs","   ")[0],400)
        self.assertEqual(self.request("/runs","x"*4097)[0],400)
        self.assertEqual(self.request("/runs/missing")[0],404)

    def test_sse_reconnect_cursor(self):
        run = self.submit()
        run_once(self.path,"worker")
        status,body = self.request("/runs/"+run+"/events",cursor=0)
        self.assertEqual(status,200)
        self.assertEqual([x for x in body.splitlines() if x.startswith("id:")],
                         ["id: 1","id: 2","id: 3","id: 4"])
        status,body = self.request("/runs/"+run+"/events",cursor=2)
        self.assertEqual([x for x in body.splitlines() if x.startswith("id:")],
                         ["id: 3","id: 4"])
        self.assertEqual(self.request("/runs/"+run+"/events",cursor=9)[0],400)

    def test_recover_expired_owner_from_new_connection(self):
        run = self.submit()
        with closing(AgentStore(self.path,lambda:100)) as old:
            lease = old.claim("old",10)
            old.append(lease,"analysis_started")
            self.assertTrue(run_once(self.path,"new",clock=lambda:110))
            with self.assertRaises(LostLease):
                old.finish_task(lease,"stale")
        status,data = self.request("/runs/"+run)
        self.assertEqual((data["state"],data["epoch"],data["result"]),("succeeded",2,"words=3"))

    def test_result_and_state_atomic(self):
        run = self.submit()
        with closing(AgentStore(self.path,lambda:100)) as store:
            lease=store.claim("worker",10)
            store.db.execute("""CREATE TRIGGER fail_finish BEFORE INSERT ON events
                WHEN NEW.kind='succeeded' BEGIN SELECT RAISE(ABORT,'injected'); END""")
            with self.assertRaises(Exception):
                store.finish_task(lease,"result")
            task=store.task(run)
            self.assertEqual((task["state"],task["result"],task["seq"]),("running",None,2))

    def test_http_approval_and_cancel(self):
        base="http://127.0.0.1:%d"%self.server.server_port
        def post(path,body,extra=None):
            headers={"Authorization":"Bearer test-token","Content-Type":"application/json"}
            headers.update(extra or {})
            req=Request(base+path,headers=headers,data=json.dumps(body).encode())
            try:
                response=urlopen(req,timeout=5)
            except HTTPError as exc:
                response=exc
            with response:
                return response.status,json.loads(response.read())
        status,task=post("/runs",{"goal":"repair the test","require_approval":True},{"Idempotency-Key":"gate"})
        self.assertEqual((status,task["state"]),(202,"waiting_approval"))
        p="/runs/"+task["run_id"]
        self.assertEqual(post(p+"/approve",{"approval_id":"wrong","approve":True})[0],409)
        self.assertEqual(post(p+"/approve",{"approval_id":task["approval_id"],"approve":True})[1]["state"],"queued")
        self.assertEqual(post(p+"/cancel",{})[1]["state"],"canceled")
        self.assertFalse(run_once(self.path,"worker"))
        status,events=self.request(p+"/events",cursor=0)
        self.assertEqual(status,200)
        self.assertIn('"kind": "canceled"',events)
