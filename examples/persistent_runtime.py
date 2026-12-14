"""SQLite teaching model: transactional lease ownership and durable events.

The supplied clock is deterministic for tests; production must use authoritative time.
This models Run ownership only, not Session locks or external tool side effects.
"""
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

@dataclass(frozen=True)
class Lease:
    run_id: str
    worker: str
    epoch: int

class LostLease(RuntimeError):
    pass

class RuntimeStore:
    def __init__(self, path, clock):
        self.db = sqlite3.connect(path, timeout=5, isolation_level=None)
        self.clock = clock
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
          id TEXT PRIMARY KEY, state TEXT NOT NULL, worker TEXT,
          epoch INTEGER NOT NULL DEFAULT 0, expiry REAL,
          seq INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS events (
          run_id TEXT NOT NULL, seq INTEGER NOT NULL,
          kind TEXT NOT NULL, epoch INTEGER NOT NULL,
          PRIMARY KEY (run_id, seq)
        );
        """)

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _event(self, run_id, kind, epoch):
        self.db.execute("UPDATE runs SET seq=seq+1 WHERE id=?", (run_id,))
        self.db.execute(
            "INSERT INTO events SELECT id,seq,?,? FROM runs WHERE id=?",
            (kind, epoch, run_id))

    def submit(self, run_id):
        with self.transaction():
            changed = self.db.execute(
                "INSERT OR IGNORE INTO runs(id,state) VALUES (?,'queued')",
                (run_id,)).rowcount
            if changed:
                self._event(run_id, "queued", 0)

    def claim(self, worker, ttl):
        if ttl <= 0:
            raise ValueError("ttl must be positive")
        with self.transaction():
            now = self.clock()
            row = self.db.execute(
                """SELECT id,epoch FROM runs WHERE state='queued'
                OR (state='running' AND expiry<=?) ORDER BY id LIMIT 1""",
                (now,)).fetchone()
            if row is None:
                return None
            run_id, old_epoch = row
            epoch = old_epoch + 1
            self.db.execute(
                """UPDATE runs SET state='running',worker=?,epoch=?,expiry=?
                WHERE id=?""", (worker, epoch, now + ttl, run_id))
            self._event(run_id, "claimed", epoch)
            return Lease(run_id, worker, epoch)

    def _owned(self, lease, now):
        row = self.db.execute(
            """SELECT 1 FROM runs WHERE id=? AND state='running'
            AND worker=? AND epoch=? AND expiry>?""",
            (lease.run_id, lease.worker, lease.epoch, now)).fetchone()
        if not row:
            raise LostLease(lease)

    def renew(self, lease, ttl):
        if ttl <= 0:
            raise ValueError("ttl must be positive")
        with self.transaction():
            now = self.clock()
            self._owned(lease, now)
            self.db.execute("UPDATE runs SET expiry=? WHERE id=?",
                            (now + ttl, lease.run_id))

    def append(self, lease, kind):
        with self.transaction():
            self._owned(lease, self.clock())
            self._event(lease.run_id, kind, lease.epoch)

    def finish(self, lease):
        with self.transaction():
            self._owned(lease, self.clock())
            self.db.execute(
                "UPDATE runs SET state='succeeded',worker=NULL,expiry=NULL WHERE id=?",
                (lease.run_id,))
            self._event(lease.run_id, "succeeded", lease.epoch)

    def events(self, run_id, after=0):
        return self.db.execute(
            "SELECT seq,kind,epoch FROM events WHERE run_id=? AND seq>? ORDER BY seq",
            (run_id, after)).fetchall()

    def close(self):
        self.db.close()
