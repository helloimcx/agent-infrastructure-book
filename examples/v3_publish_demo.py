"""Crash-window experiment using the existing Ledger and a synthetic SQLite provider.

Each run is a separate OS process. The provider has its own database and
optionally a durable unique operation key. No external service or GitHub is contacted.
"""
import argparse
import json
import os
import sqlite3
from pathlib import Path

from durable_recovery import Ledger, NeedsReconciliation


KEY = "t1/R1/publish"
PAYLOAD = "create synthetic PR for verified artifact"


def connect_provider(directory):
    db = sqlite3.connect(directory / "provider.db")
    db.execute("CREATE TABLE IF NOT EXISTS effects (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS deliveries (id INTEGER PRIMARY KEY, operation TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS policy (singleton INTEGER PRIMARY KEY CHECK (singleton=1), unsafe INTEGER NOT NULL)")
    db.commit()
    return db


def inspect(directory):
    ledger = Ledger(directory / "ledger.db")
    provider = connect_provider(directory)
    try:
        row = ledger.db.execute("SELECT status FROM ops WHERE id = ?", (KEY,)).fetchone()
        return {
            "local": row[0] if row else "absent",
            "effects": provider.execute("SELECT COUNT(*) FROM effects").fetchone()[0],
            "requests": provider.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0],
        }
    finally:
        ledger.close()
        provider.close()


def run(directory, crash, unsafe):
    ledger = Ledger(directory / "ledger.db")
    provider = connect_provider(directory)
    try:
        with provider:
            provider.execute("INSERT OR IGNORE INTO policy VALUES (1, ?)", (int(unsafe),))
            configured = provider.execute("SELECT unsafe FROM policy WHERE singleton=1").fetchone()[0]
            if configured != int(unsafe):
                raise ValueError("cannot change the provider contract during recovery")

        def downstream(key, payload):
            if crash == "before-send":
                os._exit(71)
            # The idempotency contract is a separate transaction at the provider.
            with provider:
                delivery = provider.execute("INSERT INTO deliveries(operation) VALUES (?)", (key,))
                effect_id = f"{key}:delivery:{delivery.lastrowid}" if unsafe else key
                provider.execute("INSERT OR IGNORE INTO effects VALUES (?, ?)", (effect_id, payload))
                row = provider.execute("SELECT payload FROM effects WHERE id=?", (effect_id,)).fetchone()
                if row[0] != payload:
                    raise ValueError("provider key reused with changed payload")
            if crash == "after-effect":
                os._exit(72)
            return "accepted:" + payload

        try:
            result = ledger.run(KEY, PAYLOAD, downstream, retry_safe=not unsafe)
        except NeedsReconciliation:
            print("needs_reconciliation")
            return 2
        if crash == "after-commit":
            os._exit(73)
        print(result)
        return 0
    finally:
        ledger.close()
        provider.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("mode", choices=("run", "inspect"))
    parser.add_argument("--crash", choices=("before-send", "after-effect", "after-commit"))
    parser.add_argument("--unsafe", action="store_true", help="ledger must not retry a pending operation")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if args.mode == "inspect":
        print(json.dumps(inspect(args.directory), sort_keys=True))
        return 0
    return run(args.directory, args.crash, args.unsafe)


if __name__ == "__main__":
    raise SystemExit(main())
