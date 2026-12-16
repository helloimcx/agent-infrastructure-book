"""Standard-library tests; execute only the fixed arithmetic source contract."""
import hashlib
import tempfile
import unittest
from contextlib import closing

from execution_journal import Journal, PATH, SUITE, digest, make_result
from execution_runner import run_snapshot


def payload(content="def add(a, b):\n    return a + b\n",version=1):
    return {"path":PATH,"suite":SUITE,"version":version,
            "sha256":hashlib.sha256(content.encode()).hexdigest(),"content":content}


class ExecutorTests(unittest.TestCase):
    def test_real_process_fails_then_passes(self):
        broken=run_snapshot(payload("def add(a, b):\n    return a - b\n"))
        self.assertEqual((broken["status"],broken["exit_code"]),("failed",1))
        self.assertIn("FAIL add(2, 3)",broken["log"])
        logs=[]
        fixed=run_snapshot(payload(version=2),publish=logs.append)
        self.assertEqual((fixed["status"],fixed["exit_code"],fixed["version"]),("passed",0,2))
        self.assertIn("4/4 passed",fixed["log"])
        self.assertTrue(logs)

    def test_unsupported_source_refused(self):
        for source in ("import os\ndef add(a,b): return a+b",
                       "def add(a,b): return open('x')",
                       "def add(a,b=1): return a+b",
                       "def add(a,b): return a*b",
                       "@print\ndef add(a,b): return a+b",
                       "def add(a,b): return a.__class__"):
            with self.subTest(source=source):
                self.assertEqual(run_snapshot(payload(source))["status"],"rejected")

    def test_time_limit_and_cancel(self):
        self.assertEqual(run_snapshot(payload(),timeout=0)["status"],"timed_out")
        self.assertEqual(run_snapshot(payload(),canceled=lambda:True)["status"],"canceled")

    def test_journal_idempotence_and_snapshot_binding(self):
        with tempfile.TemporaryDirectory() as directory,closing(Journal(directory,True)) as first:
            p=payload()
            a=first.submit("op",digest(p),p)
            with closing(Journal(directory)) as other:
                self.assertEqual(first.identity,other.identity)
                self.assertEqual(other.submit("op",digest(p),p),a)
                q=payload(version=2)
                with self.assertRaises(ValueError):
                    other.submit("op",digest(q),q)
                self.assertEqual(other.claim(),("op",p))
                self.assertIsNone(first.claim())
                other.finish("op",run_snapshot(p))
                self.assertEqual(first.lookup("op")["result"]["status"],"passed")

    def test_missing_tombstone_and_running_cancel(self):
        with tempfile.TemporaryDirectory() as directory,closing(Journal(directory,True)) as j:
            p=payload()
            self.assertEqual(j.cancel("never",digest(p),p)["state"],"canceled")
            self.assertEqual(j.submit("never",digest(p),p)["state"],"canceled")
            j.submit("pending",digest(p),p)
            j.cancel("pending",digest(p),p)
            self.assertIsNone(j.claim())
            j.submit("active",digest(p),p); j.claim()
            self.assertEqual(j.cancel("active",digest(p),p)["state"],"running")
            self.assertTrue(j.canceled("active"))
            j.finish("active",run_snapshot(p,canceled=lambda:j.canceled("active")))
            self.assertEqual(j.lookup("active")["state"],"canceled")

    def test_restart_marks_unknown_without_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            p=payload()
            with closing(Journal(directory,True)) as j:
                j.submit("op",digest(p),p); j.claim()
            with closing(Journal(directory,True)) as j:
                j.recover_running()
                self.assertEqual(j.lookup("op")["state"],"unknown")
                self.assertEqual(j.submit("op",digest(p),p)["state"],"unknown")
                self.assertIsNone(j.claim())
