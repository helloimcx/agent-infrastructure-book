from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Barrier
import unittest

from v3_authorization import AuthorizationGate, Denied, Principal


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'gate.db'
        self.now = 100
        self.g = self.open()
        self.a = Principal('T1', 'alice', 'repo-A')
        self.b = Principal('T2', 'alice', 'repo-A')
        self.g.set_policy(self.a, enabled=True)
        self.g.set_policy(self.b, enabled=True)
        self.g.create_run('R1', self.a)
        self.lease = self.g.store.claim('W1', 10)
        self.args = {'branch': 'fix', 'title': 'fixture repair'}

    def open(self):
        g = AuthorizationGate(self.path, lambda: self.now)
        self.addCleanup(g.close)
        return g

    def approve(self, ttl=50):
        return self.g.approve(self.a, 'R1', 'O1', self.args, ttl)

    def admit(self, lease=None, principal=None, args=None, fail=False, approval=None):
        return self.g.admit(principal or self.a, lease or self.lease, 'O1',
                            approval or self.approval, args if args is not None else self.args, fail)

    def test_scoped_approval_and_parameter_binding(self):
        self.approval = self.approve()
        with self.assertRaises(Denied):
            self.admit(principal=self.b)
        with self.assertRaises(Denied):
            self.admit(args={'branch':'other','title':'fixture repair'})
        with self.assertRaises(Denied):
            self.admit(approval='unapproved')
        self.assertEqual(self.g.ledger('R1'), [])
        self.assertEqual(self.admit(args={'title':'fixture repair','branch':'fix'}), 'admitted')
        self.assertEqual(self.g.ledger('R1'), [('O1','admitted',1)])
        with self.assertRaises(Denied):
            self.admit()

    def test_revocation_before_admission_and_policy_aba(self):
        self.approval = self.approve()
        self.g.set_policy(self.a, enabled=False)
        with self.assertRaises(Denied):
            self.admit()
        self.g.set_policy(self.a, enabled=True)
        with self.assertRaises(Denied):
            self.admit()
        self.assertEqual(self.g.ledger('R1'), [])
        self.approval = self.approve()
        self.assertEqual(self.admit(), 'admitted')

    def test_revocation_after_admission_keeps_original_intent(self):
        self.approval = self.approve()
        self.admit()
        self.g.set_policy(self.a, enabled=False)
        self.g.cancel('R1')
        self.assertEqual(self.g.ledger('R1'), [('O1','admitted',1)])
        with self.assertRaises(Denied):
            self.admit()

    def test_worker_takeover_fences_old_approval_holder(self):
        self.approval = self.approve()
        self.now = 110
        other = self.open()
        new = other.store.claim('W2', 10)
        self.assertEqual(new.epoch, 2)
        with self.assertRaises(Denied):
            self.admit()
        self.assertEqual(other.admit(self.a, new, 'O1', self.approval, self.args), 'admitted')
        self.assertEqual(other.ledger('R1'), [('O1','admitted',2)])

    def test_expired_approval_and_cancel(self):
        self.approval = self.approve(ttl=5)
        self.now = 105
        with self.assertRaises(Denied):
            self.admit()
        self.approval = self.approve()
        self.g.cancel('R1')
        with self.assertRaises(Denied):
            self.admit()
        with self.assertRaises(Denied):
            self.approve()
        self.assertEqual(self.g.ledger('R1'), [])

    def test_rollback_then_retry_same_approval(self):
        self.approval = self.approve()
        with self.assertRaises(RuntimeError):
            self.admit(fail=True)
        other = self.open()
        self.assertEqual(other.ledger('R1'), [])
        self.assertEqual(other.admit(self.a, self.lease, 'O1', self.approval, self.args), 'admitted')

    def test_two_admissions_only_one_commit(self):
        self.approval = self.approve()
        barrier = Barrier(2)
        def actor(_):
            gate = AuthorizationGate(self.path, lambda: self.now)
            try:
                barrier.wait(timeout=5)
                return gate.admit(self.a, self.lease, 'O1', self.approval, self.args)
            except Denied:
                return 'denied'
            finally:
                gate.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(actor, [1,2])), ['admitted','denied'])
        self.assertEqual(self.g.ledger('R1'), [('O1','admitted',1)])
