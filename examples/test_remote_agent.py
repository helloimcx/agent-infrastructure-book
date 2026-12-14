import json
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from urllib.request import Request,urlopen

from agent_server import AgentStore,make_server
from persistent_runtime import LostLease
from remote_agent import FixtureProvider,RemoteStore,step,PARKED,Observation

class Crash(BaseException): pass

class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.path=self.root/"run.db"
        self.provider_path=self.root/"provider.db"
        self.now=100
        self.store=RemoteStore(self.path,lambda:self.now)
        self.provider=FixtureProvider(self.provider_path,lambda:self.now,duration=5)
        self.addCleanup(self.store.close)
        self.addCleanup(self.provider.close)
        self.rid=self.store.submit_task("key","probe")[0]

    def task(self):
        return self.store.task(self.rid)

    def count(self):
        return self.provider.db.execute("SELECT count(*) FROM executions").fetchone()[0]

    def test_poll_releases_lease_and_reuses_execution(self):
        self.assertTrue(step(self.store,self.provider,"a"))
        first=self.task()
        self.assertEqual(first["state"],"waiting_remote")
        self.assertFalse(step(self.store,self.provider,"b"))
        self.now=105
        self.assertTrue(step(self.store,self.provider,"b"))
        task=self.task()
        self.assertEqual((task["state"],task["result"],task["execution_id"],self.count()),
                         ("succeeded","sandbox-ok",first["execution_id"],1))

    def test_lost_ack_queries_without_new_start(self):
        def lost(): raise TimeoutError("response lost")
        step(self.store,self.provider,"a",after_dispatch=lost)
        self.assertEqual(self.task()["state"],"waiting_remote")
        self.assertEqual(self.count(),1)

    def test_crash_after_provider_commit_before_local_result(self):
        def crash(): raise Crash()
        with self.assertRaises(Crash):
            step(self.store,self.provider,"a",ttl=10,after_dispatch=crash)
        self.assertEqual(self.task()["operation_state"],"dispatching")
        self.assertEqual(self.count(),1)
        self.now=110
        with closing(RemoteStore(self.path,lambda:self.now)) as replacement, closing(FixtureProvider(self.provider_path,lambda:self.now)) as remote:
            step(replacement,remote,"b")
        self.assertEqual((self.task()["state"],self.task()["epoch"],self.count()),("succeeded",2,1))

    def test_unconfirmed_dispatch_parks_without_retry(self):
        lease=self.store.claim("a",10)
        self.store.prepare(lease,self.provider.identity)
        self.now=110
        step(self.store,self.provider,"b")
        self.assertEqual((self.task()["state"],self.task()["operation_state"],self.count()),(PARKED,"unknown",0))
        self.assertFalse(step(self.store,self.provider,"c"))
        self.store.cancel(self.rid)
        self.assertEqual(self.task()["state"],PARKED)

    def test_cancel_waiting_requires_provider_confirmation(self):
        step(self.store,self.provider,"a")
        self.store.cancel(self.rid)
        self.assertEqual(self.task()["state"],"cancel_requested")
        self.now=101
        step(self.store,self.provider,"b")
        self.assertEqual((self.task()["state"],self.task()["operation_state"]),("canceled","canceled"))

    def test_completed_before_cancel_reports_completed(self):
        step(self.store,self.provider,"a")
        self.store.cancel(self.rid)
        self.now=105
        step(self.store,self.provider,"b")
        self.assertEqual(self.task()["state"],"succeeded")
        self.assertEqual(self.store.events(self.rid)[-1][1],"remote_completed_after_cancel_request")

    def test_cancel_tombstone_blocks_delayed_start_and_stale_record(self):
        old=self.store.claim("a",10)
        op,_,_=self.store.prepare(old,self.provider.identity)
        self.store.cancel(self.rid)
        self.now=110
        step(self.store,self.provider,"b")
        obs=self.provider.start(op[0],op[1])
        self.assertEqual(obs.state,"canceled")
        with self.assertRaises(LostLease):
            self.store.record(old,obs)
        self.assertEqual(self.count(),1)

    def test_wrong_provider_and_mode_rejected(self):
        step(self.store,self.provider,"a")
        self.now=101
        with closing(FixtureProvider(self.root/"wrong.db",lambda:self.now)) as wrong:
            step(self.store,wrong,"b")
            self.assertEqual(wrong.db.execute("SELECT count(*) FROM executions").fetchone()[0],0)
        self.assertEqual(self.task()["state"],PARKED)
        with self.assertRaises(ValueError):
            AgentStore(self.path)
        pure=self.root/"pure.db"
        with closing(AgentStore(pure)): pass
        with self.assertRaises(ValueError):
            RemoteStore(pure)

    def test_http_run_api_reports_execution_and_cancel(self):
        server=make_server(self.path,"token",0,store_factory=RemoteStore)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            def request(path,post=False):
                req=Request("http://127.0.0.1:%d%s"%(server.server_port,path),
                            headers={"Authorization":"Bearer token"},data=b"{}" if post else None)
                with urlopen(req,timeout=5) as response:
                    return json.load(response)
            step(self.store,self.provider,"a")
            p="/runs/"+self.rid
            self.assertEqual(request(p)["operation_state"],"running")
            self.assertEqual(request(p+"/cancel",True)["state"],"cancel_requested")
            self.now=101
            step(self.store,self.provider,"b")
            self.assertEqual(request(p)["state"],"canceled")
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
