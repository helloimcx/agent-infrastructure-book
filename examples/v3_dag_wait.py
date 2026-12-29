"""One-slot parent-child wait seam, not a general DAG/lease scheduler.

SQLite is real and persisted across connections; child outcome is a fixture.
"""
import json
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path


class WaitDemo:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5)
        with self.tx():
            self.db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY, state TEXT NOT NULL, result_ref TEXT)""")
            self.db.execute("INSERT OR IGNORE INTO tasks VALUES ('parent','ready',NULL)")

    def close(self):
        self.db.close()

    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def state(self, task):
        row = self.db.execute("SELECT state FROM tasks WHERE id=?", (task,)).fetchone()
        return row[0] if row else None

    def result(self, task):
        return self.db.execute("SELECT result_ref FROM tasks WHERE id=?", (task,)).fetchone()[0]

    def claim(self):
        with self.tx():
            if self.db.execute("SELECT 1 FROM tasks WHERE state='running'").fetchone():
                return None
            row = self.db.execute("SELECT id FROM tasks WHERE state='ready' ORDER BY id LIMIT 1").fetchone()
            if row is None:
                return None
            self.db.execute("UPDATE tasks SET state='running' WHERE id=?", row)
            return row[0]

    def park(self, after_insert=lambda: None):
        with self.tx():
            if self.state("parent") != "running" or self.state("child") is not None:
                raise ValueError("not an initial parent delegation")
            self.db.execute("INSERT INTO tasks VALUES ('child','ready',NULL)")
            after_insert()
            self.db.execute("UPDATE tasks SET state='waiting_child' WHERE id='parent'")

    def finish_child(self, ref):
        with self.tx():
            if self.state("child") != "running":
                raise ValueError("child not running")
            state = "succeeded" if ref is not None else "failed"
            self.db.execute("UPDATE tasks SET state=?,result_ref=? WHERE id='child'", (state, ref))

    def wake(self):
        # Scan authoritative child terminal, not a transient completion notification.
        with self.tx():
            return self.db.execute("""UPDATE tasks SET
                state = CASE WHEN (SELECT state FROM tasks WHERE id='child')='succeeded'
                             THEN 'ready' ELSE 'failed' END,
                result_ref = (SELECT result_ref FROM tasks WHERE id='child')
                WHERE id='parent' AND state='waiting_child' AND EXISTS(
                    SELECT 1 FROM tasks WHERE id='child' AND state IN ('succeeded','failed'))
                """).rowcount


def demonstrate():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "wait.sqlite"
        with closing(WaitDemo(path)) as db:
            first = db.claim()
            db.park()
            child = db.claim()
            db.finish_child("fixture-report-v2")
        # Separate connection: no callback from the previous worker survives.
        with closing(WaitDemo(path)) as db:
            before = db.state("parent")
            woken = db.wake()
            again = db.wake()
            return dict(first=first, after_park=child, before_scan=before,
                        woken=woken, duplicate_scan=again, after_scan=db.claim(),
                        result_ref=db.result("parent"))


if __name__ == "__main__":
    print(json.dumps(demonstrate(), ensure_ascii=False))
