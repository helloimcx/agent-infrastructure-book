import unittest
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from agent_server import AgentStore
from v3_acceptance_demo import run_demo


class AcceptanceDemoTests(unittest.TestCase):
    def test_same_intent_after_lost_ack(self):
        report = run_demo()
        self.assertEqual(report["retry_status"], 200)
        self.assertEqual(report["changed_goal_status"], 409)
        self.assertEqual(report["same_run"], True)
        self.assertEqual(report["requests_count"], 1)
        self.assertEqual(report["initial_events"], [[1, "queued", 0]])
        self.assertEqual(report["final_state"], "succeeded")
        self.assertEqual(report["final_result"], "words=3")
        self.assertEqual(report["events"], [
            [1, "queued", 0], [2, "claimed", 1],
            [3, "analysis_started", 1], [4, "succeeded", 1],
        ])
        self.assertEqual(report["replay_after_2"], [3, 4])

    def test_acceptance_rollback_if_initial_event_fails(self):
        with tempfile.TemporaryDirectory() as directory, closing(
            AgentStore(Path(directory) / "store.db")
        ) as store:
            store.db.execute("""CREATE TRIGGER fail_accept BEFORE INSERT ON events
                WHEN NEW.kind='queued' BEGIN SELECT RAISE(ABORT,'injected'); END""")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "injected"):
                store.submit_task("R1", "repair the test")
            for table in ("runs", "requests", "events"):
                self.assertEqual(store.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            store.db.execute("DROP TRIGGER fail_accept")
            run_id, created = store.submit_task("R1", "repair the test")
            self.assertTrue(created)
            self.assertEqual(store.events(run_id), [(1, "queued", 0)])
