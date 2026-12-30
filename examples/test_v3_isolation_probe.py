import os
import unittest
from v3_isolation_probe import run_demo


@unittest.skipUnless(os.name == "posix", "requires POSIX descriptor limits")
class IsolationProbeTests(unittest.TestCase):
    def test_cwd_and_clean_environment_do_not_confine_filesystem(self):
        report = run_demo()
        self.assertTrue(report["explicit_env"]["synthetic_env_visible"])
        self.assertFalse(report["clean_env"]["synthetic_env_visible"])
        for key in ("explicit_env", "clean_env"):
            self.assertTrue(report[key]["workspace_file_visible"])
            self.assertTrue(report[key]["sibling_fixture_visible"])

    def test_child_limit_rejects_excess_descriptors_but_not_file_access(self):
        limited = run_demo()["limited"]
        self.assertTrue(limited["descriptor_limit_reached"])
        self.assertLess(limited["opened"], 64)
        self.assertTrue(limited["sibling_fixture_visible"])
        self.assertFalse(limited["synthetic_env_visible"])
