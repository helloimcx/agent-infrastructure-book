import tempfile
import unittest
from pathlib import Path

from v3_project_coordinator import ProjectStore, Target, Evidence, Conflict, notification_decision

A = Target("repo", "head-a", "run-1", 1)
B = Target("repo", "head-b", "run-2", 1)


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "project.db"
        self.s = ProjectStore(self.path)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: self.s.close())

    def park(self, target=A, expected=0):
        return self.s.park("p", "thread", "message-1", target, expected)

    def test_event_before_park_and_restart(self):
        self.assertTrue(self.s.receive("p", "evt", A))
        self.park()
        self.s.close()
        self.s = ProjectStore(self.path)
        self.assertEqual(self.s.scan(), 1)
        self.assertEqual(self.s.scan(), 0)
        self.assertEqual(self.s.state("p", "thread"), (1, "ready"))
        self.assertEqual(self.s.wake_count(), 1)

    def test_duplicate_delivery_payload_conflict(self):
        self.assertTrue(self.s.receive("p", "evt", A))
        self.assertFalse(self.s.receive("p", "evt", A))
        with self.assertRaises(Conflict):
            self.s.receive("p", "evt", B)
        self.assertTrue(self.s.receive("other", "evt", B))

    def test_park_commit_rollback(self):
        self.s.receive("p", "evt", A)
        with self.assertRaises(RuntimeError):
            self.s.park("p", "thread", "message-1", A, 0, fault=True)
        self.assertIsNone(self.s.state("p", "thread"))
        self.assertEqual(self.s.scan(), 0)
        self.park()
        self.assertEqual(self.s.scan(), 1)

    def test_scan_commit_rollback(self):
        self.park()
        self.s.receive("p", "evt", A)
        with self.assertRaises(RuntimeError):
            self.s.scan(fault=True)
        self.assertEqual(self.s.state("p", "thread"), (1, "waiting"))
        self.assertEqual(self.s.wake_count(), 0)
        self.assertEqual(self.s.scan(), 1)

    def test_hint_not_success_and_wrong_evidence(self):
        self.park()
        self.s.receive("p", "evt", A)
        self.s.scan()
        self.assertFalse(self.s.resolve("p", "thread", 1, Evidence(B, "success")))
        self.assertFalse(self.s.resolve("p", "thread", 1, Evidence(A, "pending")))
        self.assertEqual(self.s.state("p", "thread"), (1, "ready"))
        self.assertTrue(self.s.resolve("p", "thread", 1, Evidence(A, "success")))
        self.assertEqual(self.s.state("p", "thread"), (1, "verified"))
        self.assertFalse(self.s.resolve("p", "thread", 1, Evidence(A, "success")))

    def test_failure_and_stale_generation(self):
        self.park()
        self.s.receive("p", "evt", A)
        self.s.scan()
        self.assertTrue(self.s.resolve("p", "thread", 1, Evidence(A, "failure")))
        self.assertEqual(self.s.state("p", "thread"), (1, "repair"))
        self.park(B, 1)
        self.assertEqual(self.s.scan(), 0)
        self.s.receive("p", "new-evt", B)
        self.s.scan()
        self.assertFalse(self.s.resolve("p", "thread", 1, Evidence(A, "success")))
        self.assertTrue(self.s.resolve("p", "thread", 2, Evidence(B, "success")))

    def test_resolution_rollback_keeps_obligation(self):
        self.park()
        self.s.receive("p", "evt", A)
        self.s.scan()
        with self.assertRaises(RuntimeError):
            self.s.resolve("p", "thread", 1, Evidence(A, "success"), fault=True)
        self.assertEqual(self.s.state("p", "thread"), (1, "ready"))
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM resolutions").fetchone()[0], 0)
        self.assertTrue(self.s.resolve("p", "thread", 1, Evidence(A, "success")))

    def test_root_and_generation_bound(self):
        self.park()
        self.s.receive("p", "evt", A)
        self.s.scan()
        self.s.resolve("p", "thread", 1, Evidence(A, "failure"))
        with self.assertRaises(Conflict):
            self.s.park("p", "thread", "other-message", B, 1)
        with self.assertRaises(Conflict):
            self.park(B, 0)
        self.assertEqual(self.park(B, 1), 2)

    def test_rerun_and_cross_project_hints(self):
        self.park(Target("repo", "head-a", "run-1", 2))
        self.s.receive("p", "old-attempt", A)
        self.s.receive("other", "another-project", Target("repo", "head-a", "run-1", 2))
        self.assertEqual(self.s.scan(), 0)
        self.s.receive("p", "new-attempt", Target("repo", "head-a", "run-1", 2))
        self.assertEqual(self.s.scan(), 1)

    def test_cancel_fences_late_wake(self):
        self.park()
        self.s.receive("p", "evt", A)
        self.s.scan()
        self.assertTrue(self.s.cancel("p", "thread", 1))
        self.assertFalse(self.s.resolve("p", "thread", 1, Evidence(A, "success")))
        self.assertEqual(self.s.scan(), 0)
        with self.assertRaises(Conflict):
            self.park(B, 1)

    def test_two_scanners(self):
        from concurrent.futures import ThreadPoolExecutor
        self.park()
        self.s.receive("p", "evt", A)
        def scan(_):
            other = ProjectStore(self.path)
            try:
                return other.scan()
            finally:
                other.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(scan, range(2))), [0, 1])
        self.assertEqual(self.s.wake_count(), 1)

    def test_memory_conflict_read_merge_retry(self):
        self.assertEqual(self.s.write_memory("p", "deploy", None, "base"), 1)
        other = ProjectStore(self.path)
        self.addCleanup(other.close)
        self.assertEqual(other.read_memory("p", "deploy"), (1, "base"))
        self.assertEqual(self.s.write_memory("p", "deploy", 1, "base+A"), 2)
        with self.assertRaises(Conflict):
            other.write_memory("p", "deploy", 1, "base+B")
        self.assertEqual(other.read_memory("p", "deploy"), (2, "base+A"))
        self.assertEqual(other.write_memory("p", "deploy", 2, "base+A+B"), 3)
        self.assertEqual(self.s.read_memory("p", "deploy"), (3, "base+A+B"))
        self.assertIsNone(self.s.read_memory("other", "deploy"))
        with self.assertRaises(Conflict):
            other.write_memory("p", "deploy", None, "overwrite")

    def test_attention_bounded_and_urgent(self):
        self.assertEqual(notification_decision("progress", 100, 0, 99), "silent")
        self.assertEqual(notification_decision("finished", 100, 90, 98), "hold")
        self.assertEqual(notification_decision("finished", 151, 90, 150), "send")
        self.assertEqual(notification_decision("finished", 110, 90, 95), "send")
        self.assertEqual(notification_decision("needs_user", 100, 90, 99), "send")
        self.assertEqual(notification_decision("unrecoverable", 100, 90, 99), "send")


if __name__ == "__main__":
    unittest.main()
