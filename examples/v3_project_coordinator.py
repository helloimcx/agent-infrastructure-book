"""Small local teaching model, not Claude internals or a webhook receiver.

Input scope, targets and evidence are trusted fixtures. A wake is a durable
obligation, not proof of CI success or permission to merge.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sqlite3
import tempfile


class Conflict(Exception):
    pass


@dataclass(frozen=True)
class Target:
    repository: str
    head: str
    workflow_run: str
    attempt: int

    def key(self):
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class Evidence:
    target: Target
    outcome: str  # pending, failure or success; one fixed check in this lab


class ProjectStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS threads (
          project TEXT, thread TEXT, root_message TEXT NOT NULL,
          generation INTEGER NOT NULL, target TEXT NOT NULL, state TEXT NOT NULL,
          PRIMARY KEY(project, thread));
        CREATE TABLE IF NOT EXISTS hints (
          project TEXT, event_id TEXT, target TEXT NOT NULL,
          PRIMARY KEY(project, event_id));
        CREATE TABLE IF NOT EXISTS wakes (
          project TEXT, thread TEXT, generation INTEGER, target TEXT NOT NULL,
          PRIMARY KEY(project, thread, generation));
        CREATE TABLE IF NOT EXISTS resolutions (
          project TEXT, thread TEXT, generation INTEGER, target TEXT NOT NULL,
          outcome TEXT NOT NULL, PRIMARY KEY(project, thread, generation));
        CREATE TABLE IF NOT EXISTS memory (
          project TEXT, subject TEXT, version INTEGER NOT NULL, body TEXT NOT NULL,
          PRIMARY KEY(project, subject));
        """)

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def close(self):
        self.db.close()

    def receive(self, project, event_id, target):
        """Persist a hint. Same identity with different contents is a conflict."""
        with self.transaction():
            row = self.db.execute(
                "SELECT target FROM hints WHERE project=? AND event_id=?",
                (project, event_id)).fetchone()
            if row:
                if row[0] != target.key():
                    raise Conflict("event identity reused with distinct target")
                return False
            self.db.execute("INSERT INTO hints VALUES(?,?,?)",
                            (project, event_id, target.key()))
            return True

    def park(self, project, thread, root_message, target, expected, fault=False):
        """Record an exact waiting predicate and generation atomically."""
        with self.transaction():
            row = self.db.execute(
                "SELECT generation,state,root_message,target FROM threads "
                "WHERE project=? AND thread=?", (project, thread)).fetchone()
            if row is None:
                if expected != 0:
                    raise Conflict("unknown thread generation")
                self.db.execute("INSERT INTO threads VALUES(?,?,?,?,?,'waiting')",
                                (project, thread, root_message, 1, target.key()))
            else:
                generation, state, root, previous = row
                if (generation != expected or state != "repair"
                        or root != root_message or previous == target.key()):
                    raise Conflict("stale or invalid waiting transition")
                # This teaching flow changes target only after a verified failure.
                self.db.execute(
                    "UPDATE threads SET generation=?,target=?,state='waiting' "
                    "WHERE project=? AND thread=?",
                    (expected + 1, target.key(), project, thread))
            if fault:
                raise RuntimeError("injected before park commit")
            return expected + 1

    def scan(self, fault=False):
        """Durable scan: events may arrive on either side of park, no signal needed."""
        with self.transaction():
            rows = self.db.execute("""
                SELECT project,thread,generation,target FROM threads t
                WHERE state='waiting' AND EXISTS (
                  SELECT 1 FROM hints h
                  WHERE h.project=t.project AND h.target=t.target)
                ORDER BY project,thread
            """).fetchall()
            for project, thread, generation, target in rows:
                self.db.execute("INSERT INTO wakes VALUES(?,?,?,?)",
                                (project, thread, generation, target))
                self.db.execute("UPDATE threads SET state='ready' "
                                "WHERE project=? AND thread=? AND generation=?",
                                (project, thread, generation))
            if fault:
                raise RuntimeError("injected before scan commit")
            return len(rows)

    def resolve(self, project, thread, generation, evidence, fault=False):
        """Consume a fixture provider read, not an event payload or model claim."""
        if evidence.outcome not in {"pending", "failure", "success"}:
            raise ValueError("invalid evidence outcome")
        if evidence.outcome == "pending":
            return False
        state = "verified" if evidence.outcome == "success" else "repair"
        with self.transaction():
            changed = self.db.execute("""
                UPDATE threads SET state=?
                WHERE project=? AND thread=? AND generation=?
                  AND state='ready' AND target=?
            """, (state, project, thread, generation, evidence.target.key())).rowcount
            if not changed:
                return False
            self.db.execute("INSERT INTO resolutions VALUES(?,?,?,?,?)",
                            (project, thread, generation, evidence.target.key(),
                             evidence.outcome))
            if fault:
                raise RuntimeError("injected before resolve commit")
            return True

    def cancel(self, project, thread, generation):
        with self.transaction():
            return bool(self.db.execute("""
                UPDATE threads SET state='canceled'
                WHERE project=? AND thread=? AND generation=?
                  AND state IN ('waiting','ready','repair')
            """, (project, thread, generation)).rowcount)

    def state(self, project, thread):
        return self.db.execute("SELECT generation,state FROM threads "
                               "WHERE project=? AND thread=?",
                               (project, thread)).fetchone()

    def wake_count(self):
        return self.db.execute("SELECT count(*) FROM wakes").fetchone()[0]

    def read_memory(self, project, subject):
        return self.db.execute("SELECT version,body FROM memory "
                               "WHERE project=? AND subject=?",
                               (project, subject)).fetchone()

    def write_memory(self, project, subject, expected, body):
        with self.transaction():
            if expected is None:
                changed = self.db.execute(
                    "INSERT INTO memory VALUES(?,?,1,?) "
                    "ON CONFLICT(project,subject) DO NOTHING",
                    (project, subject, body)).rowcount
            else:
                changed = self.db.execute(
                    "UPDATE memory SET body=?,version=version+1 "
                    "WHERE project=? AND subject=? AND version=?",
                    (body, project, subject, expected)).rowcount
            if not changed:
                raise Conflict("memory version conflict")
            return 1 if expected is None else expected + 1


def notification_decision(kind, now, first_pending, last_user_message):
    """Illustrative policy (seconds), not a reproduction of Claude's timers.

    The caller must persist the original pending time and delivery state.
    """
    if kind == "progress":
        return "silent"
    if kind in {"needs_user", "unrecoverable"}:
        return "send"
    if kind != "finished":
        raise ValueError("unknown notification kind")
    if now - first_pending >= 60 or now - last_user_message >= 10:
        return "send"
    return "hold"


def demo():
    a = Target("repo", "head-a", "run-1", 1)
    b = Target("repo", "head-b", "run-2", 1)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "project.db"
        s = ProjectStore(path)
        s.receive("p", "evt-a", a)  # early callback
        s.park("p", "thread", "message-1", a, 0)
        s.close()  # no wake signal
        s = ProjectStore(path)
        recovered = s.scan()
        duplicate = s.scan()
        s.resolve("p", "thread", 1, Evidence(a, "failure"))
        s.park("p", "thread", "message-1", b, 1)
        stale = s.scan()
        s.receive("p", "evt-b", b)
        s.scan()
        stale_result = s.resolve("p", "thread", 1, Evidence(a, "success"))
        s.resolve("p", "thread", 2, Evidence(b, "success"))
        s.write_memory("p", "deploy", None, "base")
        s.write_memory("p", "deploy", 1, "base+A")
        try:
            s.write_memory("p", "deploy", 1, "base+B")
        except Conflict:
            conflict = True
        else:
            conflict = False
        s.write_memory("p", "deploy", 2, "base+A+B")  # scripted merge after reread
        result = dict(recovered=recovered, duplicate=duplicate, stale_wake=stale,
                      stale_result=stale_result, state=s.state("p", "thread"),
                      wakes=s.wake_count(), conflict=conflict,
                      memory=s.read_memory("p", "deploy"))
        s.close()
        return result


if __name__ == "__main__":
    print(json.dumps(demo(), sort_keys=True))
