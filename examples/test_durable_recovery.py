import tempfile
import unittest
from pathlib import Path
from durable_recovery import Ledger, IdempotentService, SimulatedCrash, NeedsReconciliation

class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.db"
        self.service = IdempotentService()

    def test_crash_then_recover(self):
        ledger = Ledger(self.path)
        with self.assertRaises(SimulatedCrash):
            ledger.run("t/r/op", "payload", self.service, retry_safe=True, crash=True)
        ledger.close()
        ledger = Ledger(self.path)
        self.addCleanup(ledger.close)
        self.assertEqual(ledger.run("t/r/op", "payload", self.service, retry_safe=True), "accepted:payload")
        self.assertEqual(len(self.service.effects), 1)
        self.assertEqual(self.service.calls, 2)

    def test_completed_not_reexecuted(self):
        ledger = Ledger(self.path)
        self.addCleanup(ledger.close)
        for _ in range(2):
            ledger.run("op", "same", self.service, retry_safe=True)
        self.assertEqual(self.service.calls, 1)

    def test_parameter_conflict(self):
        ledger = Ledger(self.path)
        self.addCleanup(ledger.close)
        ledger.run("op", "a", self.service, retry_safe=True)
        with self.assertRaises(ValueError):
            ledger.run("op", "b", self.service, retry_safe=True)

    def test_unsafe_pending_requires_review(self):
        ledger = Ledger(self.path)
        self.addCleanup(ledger.close)
        with self.assertRaises(SimulatedCrash):
            ledger.run("op", "a", self.service, retry_safe=False, crash=True)
        with self.assertRaises(NeedsReconciliation):
            ledger.run("op", "a", self.service, retry_safe=False)
        self.assertEqual(self.service.calls, 1)
