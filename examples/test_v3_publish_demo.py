import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("v3_publish_demo.py")


class ProcessRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def invoke(self, name, mode, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root / name), mode, *args],
            capture_output=True, text=True, timeout=15,
        )

    def status(self, name):
        p = self.invoke(name, "inspect")
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_two_histories_same_local_state(self):
        self.assertEqual(self.invoke("before", "run", "--crash", "before-send").returncode, 71)
        self.assertEqual(self.invoke("after", "run", "--crash", "after-effect").returncode, 72)
        before, after = self.status("before"), self.status("after")
        self.assertEqual(before["local"], after["local"])
        self.assertEqual((before["effects"], after["effects"]), (0, 1))

    def test_idempotent_recovery_then_completed_replay(self):
        self.assertEqual(self.invoke("retry", "run", "--crash", "after-effect").returncode, 72)
        self.assertEqual(self.invoke("retry", "run").returncode, 0)
        s = self.status("retry")
        self.assertEqual((s["local"], s["effects"], s["requests"]), ("completed", 1, 2))
        self.assertEqual(self.invoke("retry", "run").returncode, 0)
        self.assertEqual(self.status("retry"), s)

    def test_crash_after_commit_does_not_resend(self):
        self.assertEqual(self.invoke("committed", "run", "--crash", "after-commit").returncode, 73)
        self.assertEqual(self.invoke("committed", "run").returncode, 0)
        self.assertEqual(self.status("committed")["requests"], 1)

    def test_non_idempotent_policy_holds(self):
        self.assertEqual(self.invoke("unsafe", "run", "--unsafe", "--crash", "after-effect").returncode, 72)
        self.assertEqual(self.invoke("unsafe", "run", "--unsafe").returncode, 2)
        self.assertEqual(self.status("unsafe")["requests"], 1)
        self.assertEqual(self.status("unsafe")["local"], "pending")
        self.assertNotEqual(self.invoke("unsafe", "run").returncode, 0)
        self.assertEqual(self.status("unsafe")["requests"], 1)
