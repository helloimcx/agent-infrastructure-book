import tempfile
import unittest
from pathlib import Path

from persistent_runtime import RuntimeStore
from v3_projections import RunProjection, MemoryAuthority, MemoryIndex, Gap, Conflict


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def open(self, cls, name, *args):
        x = cls(self.root / name, *args)
        self.addCleanup(x.close)
        return x

    def test_run_projection_recovers_after_failed_transaction(self):
        runtime = self.open(RuntimeStore, 'run.db', lambda: 100)
        runtime.submit('R1')
        lease = runtime.claim('W1', 10)
        runtime.finish(lease)
        p = self.open(RunProjection, 'projection.db')
        events = runtime.events('R1')
        self.assertTrue(p.apply('R1', events[0]))
        with self.assertRaises(RuntimeError):
            p.apply('R1', events[1], fail=True)
        self.assertEqual(p.get('R1'), (1, 'queued'))
        p2 = self.open(RunProjection, 'projection.db')
        for e in runtime.events('R1', after=p2.get('R1')[0]):
            self.assertTrue(p2.apply('R1', e))
        self.assertFalse(p2.apply('R1', events[-1]))
        self.assertEqual(p2.get('R1'), (3, 'succeeded'))

    def test_run_gap_does_not_skip_unseen_event(self):
        p = self.open(RunProjection, 'projection.db')
        with self.assertRaises(Gap):
            p.apply('R1', (2, 'claimed', 1))
        self.assertEqual(p.get('R1'), (0, None))

    def test_authority_mutation_and_outbox_rollback_together(self):
        a = self.open(MemoryAuthority, 'memory.db')
        with self.assertRaises(RuntimeError):
            a.publish('T1', 'repo-A', 'python', 0, 'Python 3.12', 'config@v1', fail=True)
        self.assertEqual(a.changes(), [])
        self.assertIsNone(a.current('T1', 'repo-A', 'python'))
        a.publish('T1', 'repo-A', 'python', 0, 'Python 3.12', 'config@v1')
        with self.assertRaises(Conflict):
            a.publish('T1', 'repo-A', 'python', 0, 'Python 3.13', 'config@v2')
        self.assertEqual(len(a.changes()), 1)

    def test_stale_index_never_returns_old_fact_or_cross_scope(self):
        a = self.open(MemoryAuthority, 'memory.db')
        i = self.open(MemoryIndex, 'index.db')
        v1 = a.publish('T1', 'repo-A', 'python', 0, 'Python 3.12', 'config@v1')
        other = a.publish('T2', 'repo-A', 'python', 0, 'Python 3.10', 'config@other')
        for change in [v1, other]:
            i.apply(change)
        self.assertEqual(i.retrieve(a, 'T1', 'repo-A', 'Python'), [v1])
        self.assertEqual(i.retrieve(a, 'T1', 'repo-B', 'Python'), [])
        v2 = a.publish('T1', 'repo-A', 'python', 1, 'Python 3.13', 'config@v2')
        self.assertEqual(i.retrieve(a, 'T1', 'repo-A', 'Python'), [])
        i.apply(v2)
        self.assertEqual(i.retrieve(a, 'T1', 'repo-A', 'Python'), [v2])
        self.assertFalse(i.apply(v1))

    def test_delete_before_old_message_and_reopen(self):
        a = self.open(MemoryAuthority, 'memory.db')
        v1 = a.publish('T1', 'repo-A', 'python', 0, 'Python 3.12', 'config@v1')
        i = self.open(MemoryIndex, 'index.db')
        i.apply(v1)
        v2 = a.publish('T1', 'repo-A', 'python', 1, None, None)
        self.assertEqual(i.retrieve(a, 'T1', 'repo-A', 'Python'), [])
        i.apply(v2)
        i2 = self.open(MemoryIndex, 'index.db')
        self.assertFalse(i2.apply(v1))
        self.assertEqual(i2.retrieve(a, 'T1', 'repo-A', 'Python'), [])
        self.assertEqual(i2.version('T1', 'repo-A', 'python'), 2)
        self.assertFalse(i2.apply(v2))
        self.assertIsNone(a.current('T1', 'repo-A', 'python').content)
        with self.assertRaises(Conflict):
            a.publish('T1', 'repo-A', 'python', 1, 'Python 3.12', 'stale-candidate')

    def test_conflicting_same_version_index_event_rejected(self):
        from dataclasses import replace
        a = self.open(MemoryAuthority, 'memory.db')
        i = self.open(MemoryIndex, 'index.db')
        v1 = a.publish('T1', 'repo-A', 'python', 0, 'Python 3.12', 'config@v1')
        i.apply(v1)
        with self.assertRaises(Conflict):
            i.apply(replace(v1, content='altered'))

    def test_outbox_replay_after_reopen_without_delivery_receipt(self):
        a = self.open(MemoryAuthority, 'memory.db')
        a.publish('T1', 'repo-A', 'python', 0, 'Python 3.12', 'config@v1')
        a.publish('T1', 'repo-A', 'python', 1, 'Python 3.13', 'config@v2')
        # New connection after no notification/receipt; the durable outbox is
        # the source of complete immutable revisions, not a model rerun.
        a2 = self.open(MemoryAuthority, 'memory.db')
        i = self.open(MemoryIndex, 'index.db')
        revisions = a2.changes()
        self.assertEqual([r.version for r in revisions], [1, 2])
        self.assertTrue(i.apply(revisions[1]))
        i2 = self.open(MemoryIndex, 'index.db')
        self.assertFalse(i2.apply(revisions[0]))
        self.assertFalse(i2.apply(revisions[1]))
        self.assertEqual(i2.retrieve(a2, 'T1', 'repo-A', 'Python'), [revisions[1]])
