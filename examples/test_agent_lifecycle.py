import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from agent_server import AgentStore, Conflict, run_once
from persistent_runtime import LostLease

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"demo.db"
        self.now=100
        self.store=AgentStore(self.path,lambda:self.now)
        self.addCleanup(self.store.close)

    def task(self,gated=False):
        return self.store.submit_task("key","a b",gated)[0]

    def test_approval_gate_and_repeat(self):
        r=self.task(True)
        a=self.store.task(r)["approval_id"]
        self.assertIsNone(self.store.claim("worker",10))
        with self.assertRaises(Conflict):
            self.store.decide(r,"wrong",True)
        self.store.decide(r,a,True)
        self.store.decide(r,a,True)
        self.assertTrue(run_once(self.path,"worker",clock=lambda:100))
        self.assertEqual(self.store.task(r)["result"],"words=2")
        self.assertEqual([e[1] for e in self.store.events(r)].count("approved"),1)

    def test_denial_and_idempotency_scope(self):
        r=self.task(True)
        with self.assertRaises(Conflict):
            self.store.submit_task("key","a b",False)
        a=self.store.task(r)["approval_id"]
        self.store.decide(r,a,False)
        self.assertEqual(self.store.task(r)["state"],"canceled")
        self.assertIsNone(self.store.claim("worker",10))
        with self.assertRaises(Conflict):
            self.store.decide(r,a,True)

    def test_cancel_waiting_rejects_late_approval(self):
        r=self.task(True)
        a=self.store.task(r)["approval_id"]
        self.store.cancel(r)
        with self.assertRaises(Conflict):
            self.store.decide(r,a,True)
        self.assertEqual(self.store.task(r)["state"],"canceled")

    def test_cancel_queued(self):
        r=self.task()
        self.store.cancel(r)
        self.store.cancel(r)
        self.assertEqual(self.store.task(r)["state"],"canceled")
        self.assertEqual(len(self.store.events(r)),2)
        self.assertIsNone(self.store.claim("worker",10))

    def test_cancel_running_fences_completion(self):
        r=self.task()
        lease=self.store.claim("worker",10)
        self.store.cancel(r)
        self.assertEqual(self.store.task(r)["state"],"cancel_requested")
        with self.assertRaises(LostLease):
            self.store.finish_task(lease,"late")
        self.store.acknowledge_cancel(lease)
        self.assertEqual(self.store.task(r)["state"],"canceled")

    def test_cancel_expired_owner_reaped(self):
        r=self.task()
        self.store.claim("worker",10)
        self.store.cancel(r)
        self.now=110
        with closing(AgentStore(self.path,lambda:self.now)) as other:
            other.reap_canceled()
        self.assertEqual(self.store.task(r)["state"],"canceled")

    def test_execution_failure_is_terminal(self):
        r=self.task()
        with patch("agent_server.Harness.run",side_effect=RuntimeError("injected")):
            run_once(self.path,"worker",clock=lambda:100)
        self.assertEqual(self.store.task(r)["state"],"failed")
        self.assertIsNone(self.store.claim("worker",10))

    def test_completion_wins_late_cancel(self):
        r=self.task()
        lease=self.store.claim("worker",10)
        self.store.finish_task(lease,"done")
        self.store.cancel(r)
        self.assertEqual(self.store.task(r)["state"],"succeeded")
