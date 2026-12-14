import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from persistent_runtime import RuntimeStore, LostLease

class PersistentRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "runtime.db"
        self.now = 100
        self.store = RuntimeStore(self.path, lambda: self.now)
        self.addCleanup(self.store.close)
        self.store.submit("r1")

    def test_two_connections_claim_once(self):
        barrier = Barrier(2)
        def claim(worker):
            store = RuntimeStore(self.path, lambda: self.now)
            try:
                barrier.wait(timeout=5)
                return store.claim(worker, 10)
            finally:
                store.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, ["a", "b"]))
        self.assertEqual(sum(x is not None for x in results), 1)
        self.assertEqual(self.store.events("r1"), [(1,"queued",0),(2,"claimed",1)])

    def test_takeover_after_reopen(self):
        old = self.store.claim("a", 10)
        self.store.append(old, "progress")
        self.now = 110
        other = RuntimeStore(self.path, lambda: self.now)
        self.addCleanup(other.close)
        new = other.claim("b", 10)
        self.assertEqual(new.epoch, 2)
        for action in (lambda: self.store.append(old,"stale"),
                       lambda: self.store.renew(old, 10),
                       lambda: self.store.finish(old)):
            with self.assertRaises(LostLease):
                action()
        other.finish(new)
        self.assertEqual(other.events("r1"), [(1,"queued",0),(2,"claimed",1),
            (3,"progress",1),(4,"claimed",2),(5,"succeeded",2)])

    def test_expired_even_without_takeover(self):
        lease = self.store.claim("a", 5)
        self.now = 105
        with self.assertRaises(LostLease):
            self.store.finish(lease)

    def test_renew_prevents_early_takeover(self):
        lease = self.store.claim("a", 10)
        self.now = 105
        self.store.renew(lease, 10)
        self.now = 110
        self.assertIsNone(self.store.claim("b", 10))
        self.store.finish(lease)

    def test_duplicate_submit_and_cursor(self):
        self.store.submit("r1")
        lease = self.store.claim("a", 10)
        self.store.finish(lease)
        self.store.submit("r1")
        self.assertIsNone(self.store.claim("b", 10))
        self.assertEqual(self.store.events("r1", after=2), [(3,"succeeded",1)])

    def test_event_failure_rolls_back_state(self):
        lease = self.store.claim("a", 10)
        self.store.db.execute("""CREATE TRIGGER fail_event BEFORE INSERT ON events
           WHEN NEW.kind='succeeded' BEGIN SELECT RAISE(ABORT, 'injected'); END""")
        with self.assertRaises(Exception):
            self.store.finish(lease)
        self.assertEqual(self.store.db.execute("SELECT state,seq FROM runs WHERE id='r1'").fetchone(),
                         ("running",2))
        self.store.db.execute("DROP TRIGGER fail_event")
        self.store.finish(lease)
        self.assertEqual(self.store.events("r1")[-1], (3,"succeeded",1))
