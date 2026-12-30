"""Real SQLite backup/restore cut, synthetic separate provider; no re-execution."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from remote_agent import RemoteStore, FixtureProvider, step


class RestoreCutTest(unittest.TestCase):
    def test_provider_effect_outlives_intent_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = lambda: 100
            with closing(RemoteStore(root / "source.db", clock)) as source, closing(
                    FixtureProvider(root / "provider.db", clock, duration=0)) as provider:
                rid, _ = source.submit_task("fixture", "fixed probe")
                # Backup BEFORE the durable dispatch intent, to a separate DB.
                with closing(sqlite3.connect(root / "restored.db")) as backup:
                    source.db.backup(backup)
                self.assertTrue(step(source, provider, "source-worker"))
                original = source.task(rid)
                self.assertEqual(original["state"], "succeeded")
                rows = provider.db.execute("SELECT op,id,state FROM executions").fetchall()
                self.assertEqual(rows, [(original["operation_id"], original["execution_id"], "completed")])
                # Source execution is finished. Read restored state only.
                # NEVER start a Worker against the restored database/provider.
                with closing(sqlite3.connect((root / "restored.db").as_uri()+"?mode=ro", uri=True)) as restored:
                    self.assertEqual(restored.execute("SELECT state,epoch FROM runs WHERE id=?",
                                                     (rid,)).fetchone(), ("queued", 0))
                    self.assertEqual(restored.execute("SELECT count(*) FROM remote_ops").fetchone(), (0,))
                    self.assertEqual(restored.execute("SELECT count(*) FROM events WHERE run_id=?",
                                                     (rid,)).fetchone(), (1,))
                self.assertEqual(provider.db.execute("SELECT op,id,state FROM executions").fetchall(), rows)
                print("restored queued, local ops=0; original provider completed rows=1")


if __name__ == "__main__":
    unittest.main()
