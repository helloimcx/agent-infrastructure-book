import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from v3_dreaming import Candidate, DreamingGate, EvidenceRejected, run_demo, render_note
from v3_projections import Conflict


class DreamingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'memory.db'
        self.g = DreamingGate(self.path)
        self.addCleanup(self.g.close)
        self.key = ('T1', 'repo-A', 'python')
        self.g.record_evidence(*self.key, 'config', 0, 'observation', 'Python 3.12')

    def candidate(self, expected=0, source_version=1, content='Python 3.12', source_id='config'):
        return Candidate(*self.key, expected, source_id, source_version, content)

    def test_publish_with_live_matching_evidence(self):
        item = self.g.accept(self.candidate())
        self.assertEqual(item.version, 1)
        self.assertEqual(self.g.store.changes(), [item])
        selection = self.g.select('T1', 'repo-A', ['python'], 500)
        self.assertEqual(selection.items, (item,))
        self.assertEqual(selection.units, len(render_note(item)))
        self.assertEqual(self.g.select('T1', 'repo-A', ['python'], selection.units-1).items, ())

    def test_source_changes_while_candidate_in_flight(self):
        c = self.candidate()
        self.g.record_evidence(*self.key, 'config', 1, 'observation', 'Python 3.13')
        with self.assertRaises(EvidenceRejected):
            self.g.accept(c)
        self.assertEqual(self.g.store.changes(), [])
        item = self.g.accept(self.candidate(source_version=2, content='Python 3.13'))
        self.assertEqual(item.content, 'Python 3.13')

    def test_existing_note_hidden_until_reverified_and_corrected(self):
        item = self.g.accept(self.candidate())
        self.g.record_evidence(*self.key, 'config', 1, 'observation', 'Python 3.13')
        self.assertEqual(self.g.store.current(*self.key), item)
        self.assertEqual(self.g.select('T1', 'repo-A', ['python'], 500).items, ())
        new = self.g.accept(self.candidate(expected=1, source_version=2, content='Python 3.13'))
        self.assertEqual(self.g.select('T1', 'repo-A', ['python'], 500).items, (new,))

    def test_forged_claim_other_scope_and_model_inference_rejected(self):
        for candidate in [self.candidate(content='Python 3.99'),
                          self.candidate(source_id='other')]:
            with self.assertRaises(EvidenceRejected):
                self.g.accept(candidate)
        self.g.record_evidence('T2', 'repo-A', 'python', 'other', 0, 'observation', 'Python 3.12')
        with self.assertRaises(EvidenceRejected):
            self.g.accept(self.candidate(source_id='other'))
        self.g.record_evidence(*self.key, 'model', 0, 'inference', 'Python 3.12')
        with self.assertRaises(EvidenceRejected):
            self.g.accept(self.candidate(source_id='model'))
        self.assertEqual(self.g.store.changes(), [])

    def test_withdrawal_blocks_even_rebased_candidate(self):
        self.g.accept(self.candidate())
        tombstone = self.g.withdraw(*self.key, 1)
        self.assertEqual(tombstone.version, 2)
        self.assertEqual(self.g.select('T1', 'repo-A', ['python'], 500).items, ())
        with self.assertRaises(Conflict):
            self.g.accept(self.candidate(expected=1))
        with self.assertRaises(EvidenceRejected):
            self.g.accept(self.candidate(expected=2))
        self.assertEqual(len(self.g.store.changes()), 2)

    def test_revoked_source_and_failed_commit(self):
        with self.assertRaises(RuntimeError):
            self.g.accept(self.candidate(), fail=True)
        self.assertEqual(self.g.store.changes(), [])
        self.g.accept(self.candidate())
        self.g.record_evidence(*self.key, 'config', 1, 'revoked', None)
        self.assertEqual(self.g.select('T1', 'repo-A', ['python'], 500).items, ())
        with self.assertRaises(EvidenceRejected):
            self.g.accept(self.candidate(expected=1, source_version=2))

    def test_two_independent_publishers_same_base(self):
        b = Barrier(2)
        def publish():
            g = DreamingGate(self.path)
            try:
                b.wait(timeout=5)
                g.accept(self.candidate())
                return 'accepted'
            except Conflict:
                return 'conflict'
            finally:
                g.close()
        with ThreadPoolExecutor(max_workers=2) as p:
            outcomes = list(p.map(lambda _: publish(), range(2)))
        self.assertCountEqual(outcomes, ['accepted', 'conflict'])
        self.assertEqual(len(self.g.store.changes()), 1)

    def test_evaluation_small_scripted_suite(self):
        results = run_demo()
        self.assertEqual(results['raw_only']['correct'], 4)
        self.assertEqual(results['stale_notes']['correct'], 1)
        self.assertEqual(results['verified_notes']['correct'], 4)
        self.assertEqual(results['raw_only']['fact_reads'], 4)
        self.assertEqual(results['verified_notes']['fact_reads'], 3)
        self.assertEqual(results['verified_notes']['authority_checks'], 4)
