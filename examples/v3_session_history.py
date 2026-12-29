"""Session branch/head contract using the existing SQLite transaction helper.

Workspace versions are labels, not actual snapshots. This store has no auth,
Run leasing, or external-effect recovery integration.
"""
import json
from contextlib import closing
from pathlib import Path
import tempfile
import time

from persistent_runtime import RuntimeStore


class HeadConflict(ValueError):
    pass


class HistoryStore(RuntimeStore):
    def __init__(self, path):
        super().__init__(path, time.time)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS history_entries (
            session TEXT NOT NULL, id TEXT NOT NULL, parent TEXT,
            body TEXT NOT NULL, workspace_version TEXT NOT NULL,
            PRIMARY KEY(session,id),
            FOREIGN KEY(session,parent) REFERENCES history_entries(session,id)
        );
        CREATE TABLE IF NOT EXISTS history_heads (
            session TEXT PRIMARY KEY, head TEXT NOT NULL, revision INTEGER NOT NULL,
            FOREIGN KEY(session,head) REFERENCES history_entries(session,id)
        );
        """)

    def create(self, session, root, body, workspace):
        with self.transaction():
            self.db.execute("INSERT INTO history_entries VALUES (?,?,NULL,?,?)",
                            (session, root, body, workspace))
            self.db.execute("INSERT INTO history_heads VALUES (?,?,0)", (session, root))

    def head(self, session):
        row = self.db.execute("""
            SELECT h.head,h.revision,e.workspace_version FROM history_heads h
            JOIN history_entries e ON e.session=h.session AND e.id=h.head
            WHERE h.session=?""", (session,)).fetchone()
        if row is None:
            raise HeadConflict("unknown session")
        return row

    def _advance(self, session, revision, head, target):
        updated = self.db.execute("""
            UPDATE history_heads SET head=?,revision=revision+1
            WHERE session=? AND revision=? AND head=?
        """, (target, session, revision, head)).rowcount
        if updated != 1:
            raise HeadConflict("stale session head")
        return revision + 1

    def append_entry(self, session, revision, head, entry, body, workspace):
        with self.transaction():
            if self.head(session)[:2] != (head, revision):
                raise HeadConflict("stale session head")
            self.db.execute("INSERT INTO history_entries VALUES (?,?,?,?,?)",
                            (session, entry, head, body, workspace))
            return self._advance(session, revision, head, entry)

    def checkout(self, session, revision, head, target):
        with self.transaction():
            if self.db.execute("SELECT 1 FROM history_entries WHERE session=? AND id=?",
                               (session, target)).fetchone() is None:
                raise HeadConflict("target not in session")
            return self._advance(session, revision, head, target)

    def path(self, session, leaf):
        ids = []
        while leaf is not None:
            row = self.db.execute("SELECT parent FROM history_entries WHERE session=? AND id=?",
                                  (session, leaf)).fetchone()
            if row is None:
                raise HeadConflict("unknown branch")
            ids.append(leaf)
            leaf = row[0]
        return list(reversed(ids))


def run_demo():
    with tempfile.TemporaryDirectory(prefix="miniagent-session-") as tmp:
        with closing(HistoryStore(Path(tmp) / "history.db")) as store:
            store.create("S1", "u1", "repair test", "w1")
            v1 = store.append_entry("S1", 0, "u1", "a1", "read", "w1")
            v2 = store.append_entry("S1", v1, "a1", "u2", "patch A", "w2")
            v3 = store.checkout("S1", v2, "u2", "a1")
            try:
                store.append_entry("S1", v1, "a1", "stale", "old proposal", "w2")
            except HeadConflict:
                stale_rejected = True
            else:
                stale_rejected = False
            store.append_entry("S1", v3, "a1", "u3", "patch B", "w3")
            return {"stale_rejected": stale_rejected, "head": store.head("S1"),
                    "old_branch": store.path("S1", "u2"),
                    "new_branch": store.path("S1", "u3")}


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False))
