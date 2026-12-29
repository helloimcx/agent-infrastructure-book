import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from v3_session_history import HistoryStore, HeadConflict


class SessionHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "history.db"
        self.store = HistoryStore(self.path)
        self.addCleanup(self.store.close)
        self.store.create("S1", "u1", "repair test", "w1")

    def test_branch_is_ancestry_not_append_order(self):
        s = self.store
        v1 = s.append_entry("S1", 0, "u1", "a1", "read", "w1")
        v2 = s.append_entry("S1", v1, "a1", "u2", "patch A", "w2")
        v3 = s.checkout("S1", v2, "u2", "a1")
        s.append_entry("S1", v3, "a1", "u3", "patch B", "w3")
        self.assertEqual(s.path("S1", "u3"), ["u1", "a1", "u3"])
        self.assertEqual(s.path("S1", "u2"), ["u1", "a1", "u2"])
        self.assertEqual(s.head("S1"), ("u3", 4, "w3"))

    def test_aba_revision_rejects_old_observation(self):
        s = self.store
        s.append_entry("S1", 0, "u1", "a1", "read", "w1")
        s.checkout("S1", 1, "a1", "u1")
        with self.assertRaises(HeadConflict):
            s.append_entry("S1", 0, "u1", "stale", "stale", "w1")
        self.assertEqual(s.head("S1"), ("u1", 2, "w1"))
        self.assertIsNone(s.db.execute("SELECT id FROM history_entries WHERE id='stale'").fetchone())

    def test_two_connections_only_one_append(self):
        barrier = Barrier(2)
        def append(entry):
            with closing(HistoryStore(self.path)) as store:
                barrier.wait(timeout=5)
                try:
                    return store.append_entry("S1", 0, "u1", entry, "candidate", "w2")
                except HeadConflict:
                    return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            revisions = list(pool.map(append, ["a1", "a2"]))
        self.assertEqual(revisions.count(1), 1)
        self.assertEqual(revisions.count(None), 1)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM history_entries").fetchone()[0], 2)

    def test_no_cross_session_checkout_or_parent(self):
        s = self.store
        s.create("S2", "other", "unrelated", "w9")
        with self.assertRaises(HeadConflict):
            s.checkout("S1", 0, "u1", "other")
        with self.assertRaises(HeadConflict):
            s.append_entry("S1", 0, "other", "bad", "wrong parent", "w9")
        self.assertEqual(s.head("S1"), ("u1", 0, "w1"))
