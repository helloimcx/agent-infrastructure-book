import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from contextlib import closing
from pathlib import Path

from v3_dag_wait import WaitDemo, demonstrate


class WaitContractTests(unittest.TestCase):
    def test_one_slot_progress_without_notification(self):
        self.assertEqual(demonstrate(), {
            "first": "parent", "after_park": "child",
            "before_scan": "waiting_child", "woken": 1,
            "duplicate_scan": 0, "after_scan": "parent",
            "result_ref": "fixture-report-v2",
        })

    def test_atomic_park_and_child_creation(self):
        with tempfile.TemporaryDirectory() as d, closing(WaitDemo(Path(d) / "db")) as db:
            self.assertEqual(db.claim(), "parent")
            def fail():
                raise RuntimeError("fixture before commit")
            with self.assertRaises(RuntimeError):
                db.park(after_insert=fail)
            self.assertEqual(db.state("parent"), "running")
            self.assertIsNone(db.state("child"))
            self.assertIsNone(db.claim())
            db.park()
            self.assertEqual(db.state("parent"), "waiting_child")
            self.assertEqual(db.state("child"), "ready")
            with self.assertRaises(ValueError):
                db.park()
            self.assertEqual(db.claim(), "child")

    def test_two_connections_compete_for_only_child_slot(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "db"
            with closing(WaitDemo(path)) as db:
                db.claim(); db.park()
            barrier = Barrier(2)
            def claim():
                with closing(WaitDemo(path)) as db:
                    barrier.wait(timeout=5)
                    return db.claim()
            with ThreadPoolExecutor(2) as pool:
                outcomes = [pool.submit(claim) for _ in range(2)]
                self.assertCountEqual([f.result(timeout=10) for f in outcomes], ["child", None])

    def test_reopen_and_failed_child_never_ready_parent(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "db"
            with closing(WaitDemo(path)) as db:
                db.claim(); db.park(); db.claim()
                db.finish_child(None)
            with closing(WaitDemo(path)) as db:
                self.assertEqual(db.wake(), 1)
                self.assertEqual(db.state("parent"), "failed")
                self.assertEqual(db.wake(), 0)
                self.assertIsNone(db.claim())
