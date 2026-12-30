import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from v3_activation import InboxStore, local_occurrences, occurrence_id, demonstrate


class ActivationTests(unittest.TestCase):
    def test_dst_gap_fold_and_occurrence_identity(self):
        self.assertEqual(local_occurrences(date(2026,3,8),2,30,"America/New_York"), ())
        both = local_occurrences(date(2026,11,1),1,30,"America/New_York")
        self.assertEqual([t.isoformat() for t in both],
                         ["2026-11-01T05:30:00+00:00","2026-11-01T06:30:00+00:00"])
        self.assertNotEqual(occurrence_id("s",1,both[0]),occurrence_id("s",1,both[1]))
        self.assertNotEqual(occurrence_id("s",1,both[0]),occurrence_id("s",2,both[0]))
        self.assertEqual(occurrence_id("s",1,both[0]),
                         occurrence_id("s",1,both[0].astimezone()))
        with self.assertRaises(ValueError):
            occurrence_id("s",1,datetime(2026,11,1,1,30))

    def test_accept_recovery_and_idle_wake(self):
        self.assertEqual(demonstrate(), {
            "initial_claim": None, "pending_after_reopen": 1,
            "duplicate_created": False, "materialized": 1, "repeat_scan": 0,
            "run_state": "succeeded", "events": ["queued","claimed","succeeded"],
        })

    def test_atomic_materialization_and_event_binding(self):
        with tempfile.TemporaryDirectory() as d, closing(InboxStore(Path(d)/"db",lambda:0)) as db:
            rid,created=db.accept("tenant-a/agent","ci-1",{"status":"passed"})
            self.assertTrue(created)
            self.assertEqual(db.accept("tenant-a/agent","ci-1",{"status":"passed"}),(rid,False))
            with self.assertRaises(ValueError):
                db.accept("tenant-a/agent","ci-1",{"status":"failed"})
            def crash(): raise RuntimeError("before materialize commit")
            with self.assertRaises(RuntimeError): db.materialize(after_insert=crash)
            self.assertEqual(db.pending(),1)
            self.assertIsNone(db.claim("worker",30))
            self.assertEqual(db.materialize(),1)
            self.assertEqual(db.materialize(),0)
            self.assertNotEqual(db.accept("tenant-b/agent","ci-1",{"status":"passed"})[0],rid)

    def test_two_scanners_do_not_create_duplicate_run(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"db"
            with closing(InboxStore(path,lambda:0)) as db:
                rid,_=db.accept("tenant-a/agent","callback",{"status":"passed"})
            barrier=Barrier(2)
            def scan():
                with closing(InboxStore(path,lambda:0)) as db:
                    barrier.wait(timeout=5)
                    return db.materialize()
            with ThreadPoolExecutor(2) as pool:
                fs=[pool.submit(scan) for _ in range(2)]
                self.assertCountEqual([f.result(timeout=10) for f in fs],[1,0])
            with closing(InboxStore(path,lambda:0)) as db:
                self.assertEqual(len(db.events(rid)),1)
                self.assertEqual(db.pending(),0)
