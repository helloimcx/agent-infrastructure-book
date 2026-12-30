"""Read-only present-state census over the existing independent teaching stores.

SQLite event rows have sequence numbers but no timestamps: this is not a
time-window SLI, trace collector, billing report, or cross-database snapshot.
"""
import sqlite3
from contextlib import closing
from pathlib import Path

RUNS = ("queued", "waiting_approval", "running", "cancel_requested",
        "waiting_remote", "needs_reconciliation", "succeeded", "failed", "canceled")
USAGE = ("pending", "known", "unknown")
OPERATIONS = ("dispatching", "running", "completed", "canceled", "unknown")


def fixed_counts(db, sql, states):
    counts = dict.fromkeys(states, 0)
    for state, count in db.execute(sql):
        if state not in counts:
            raise ValueError("unrecognized state; update observation schema")
        counts[state] = count
    return counts


def snapshot(path, mode, between_reads=lambda: None):
    if mode not in ("metered-chat-v1", "remote-fixture"):
        raise ValueError("unsupported observation mode")
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",
                                 uri=True, isolation_level=None)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT mode FROM agent_store_mode WHERE id=1").fetchone() != (mode,):
            raise ValueError("observation mode does not match database")
        runs = fixed_counts(db, "SELECT state,count(*) FROM runs GROUP BY state", RUNS)
        accepted = db.execute("SELECT count(*) FROM requests").fetchone()[0]
        attempts = db.execute("""SELECT count(*) FROM events
            WHERE kind IN ('claimed','remote_claimed')""").fetchone()[0]
        if sum(runs.values()) != accepted:
            raise ValueError("request/run census mismatch")
        # Hook allows a test writer to commit between SELECTs in WAL mode.
        # No such hook is exposed over a service endpoint.
        between_reads()
        result = {"accepted": accepted, "attempts": attempts, "runs": runs}
        if mode == "metered-chat-v1":
            result["usage"] = fixed_counts(db, """SELECT state,count(*)
                    FROM model_usage GROUP BY state""", USAGE)
            result["reported_tokens"] = db.execute("""SELECT coalesce(sum(total_tokens),0)
                    FROM model_usage WHERE state='known'""").fetchone()[0]
        else:
            result["operations"] = fixed_counts(db, """SELECT state,count(*)
                    FROM remote_ops GROUP BY state""", OPERATIONS)
        db.execute("COMMIT")
        return result
