import unittest
from v3_loop_demo import run_demo


class LoopDemoTests(unittest.TestCase):
    def test_real_test_failure_repair_and_success(self):
        result = run_demo()
        self.assertEqual(result["test_exit_codes"], [1, 0])
        self.assertEqual(result["tools"], ["test", "read", "patch", "test"])
        self.assertEqual(result["final"], "tests passed; patch ready")
        self.assertEqual(result["terminal"], "run_completed")

    def test_budget_stops_before_write(self):
        result = run_demo(max_steps=2)
        self.assertEqual(result["tools"], ["test", "read"])
        self.assertEqual(result["test_exit_codes"], [1])
        self.assertEqual(result["terminal"], "run_failed")
        self.assertEqual(result["patched"], False)
