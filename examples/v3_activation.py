"""Bounded time-zone and durable inbox teaching seams; no actual timer/provider.

Existing RuntimeStore owns queued Runs and leases. All identities here are
trusted synthetic scope strings, not authentication credentials.
"""
import hashlib
import json
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from persistent_runtime import RuntimeStore


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def sha(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def local_occurrences(day, hour, minute, zone):
    """Return 0, 1 or 2 UTC instants matching this local civil time."""
    target = datetime(day.year, day.month, day.day, hour, minute)
    tz = ZoneInfo(zone)
    result = set()
    for fold in (0, 1):
        utc = target.replace(tzinfo=tz, fold=fold).astimezone(timezone.utc)
        if utc.astimezone(tz).replace(tzinfo=None) == target:
            result.add(utc)
    return tuple(sorted(result))


def occurrence_id(schedule, revision, instant):
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("explicit timezone required")
    return sha([schedule, revision, instant.astimezone(timezone.utc).isoformat()])


class InboxStore(RuntimeStore):
    def __init__(self, path, clock):
        super().__init__(path, clock)
        self.db.execute("""CREATE TABLE IF NOT EXISTS inbox(
            scope TEXT NOT NULL,event_id TEXT NOT NULL,body TEXT NOT NULL,
            run_id TEXT NOT NULL UNIQUE, materialized INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(scope,event_id))""")

    def accept(self, scope, event_id, payload):
        """Durable acceptance only; not proof a Run has started."""
        rid = "event-" + sha([scope,event_id])
        body = canonical(payload)
        with self.transaction():
            row = self.db.execute("SELECT body,run_id FROM inbox WHERE scope=? AND event_id=?",
                                  (scope,event_id)).fetchone()
            if row:
                if row != (body,rid):
                    raise ValueError("conflicting event identity")
                return rid,False
            self.db.execute("INSERT INTO inbox(scope,event_id,body,run_id) VALUES(?,?,?,?)",
                            (scope,event_id,body,rid))
            return rid,True

    def pending(self):
        return self.db.execute("SELECT count(*) FROM inbox WHERE materialized=0").fetchone()[0]

    def materialize(self, after_insert=lambda:None):
        """One bounded reconciliation step; Run + event + marker share a txn."""
        with self.transaction():
            row = self.db.execute("""SELECT run_id FROM inbox WHERE materialized=0
                ORDER BY rowid LIMIT 1""").fetchone()
            if row is None:
                return 0
            rid = row[0]
            self.db.execute("INSERT INTO runs(id,state) VALUES(?,'queued')",(rid,))
            self._event(rid,"queued",0)
            after_insert()
            self.db.execute("UPDATE inbox SET materialized=1 WHERE run_id=?",(rid,))
            return 1


def demonstrate():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"inbox.sqlite"
        with closing(InboxStore(path,lambda:0)) as db:
            idle = db.claim("idle",30)
            rid,_ = db.accept("tenant-a/agent","external-fixture",{"status":"passed"})
            # Drop all transient wake notifications.
        with closing(InboxStore(path,lambda:0)) as db:
            pending = db.pending()
            _,duplicate = db.accept("tenant-a/agent","external-fixture",{"status":"passed"})
            count = db.materialize()
            again = db.materialize()
            lease = db.claim("new-worker",30)
            db.finish(lease)
            state = db.db.execute("SELECT state FROM runs WHERE id=?",(rid,)).fetchone()[0]
            return dict(initial_claim=idle,pending_after_reopen=pending,
                        duplicate_created=duplicate,materialized=count,repeat_scan=again,
                        run_state=state,events=[r[1] for r in db.events(rid)])


if __name__ == "__main__":
    print(canonical(demonstrate()))
