import unittest
from v3_remote_takeover_demo import run_demo


class RemoteTakeoverDemoTests(unittest.TestCase):
    def test_real_process_kill_between_provider_commit_and_result(self):
        r = run_demo()
        self.assertTrue(r["old_process_killed"])
        self.assertEqual(r["before_takeover"], ["running", "dispatching", 1, None])
        self.assertEqual(r["provider_rows_before"], 1)
        self.assertEqual(r["after_takeover"], ["succeeded", "completed", 2, "sandbox-ok"])
        self.assertEqual(r["provider_rows_after"], 1)
        self.assertTrue(r["same_execution"])
        self.assertEqual(r["events"], [
            [1, "queued", 0], [2, "remote_claimed", 1], [3, "remote_intent", 1],
            [4, "remote_claimed", 2], [5, "remote_completed", 2],
        ])
