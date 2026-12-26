"""Run the book example against a disposable SQLite ledger."""

import json, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))
from durable_recovery import Ledger, SimulatedCrash, IdempotentService


def trace():
    service = IdempotentService()
    with tempfile.TemporaryDirectory() as root:
        db = Path(root) / "ops.db"
        rows = []
        for action, payload in [
            ("crash", "book"),
            ("retry", "book"),
            ("conflict", "other"),
        ]:
            ledger = Ledger(db)
            try:
                value = ledger.run(
                    "t1/R7/07",
                    payload,
                    service,
                    retry_safe=True,
                    crash=action == "crash",
                )
            except (SimulatedCrash, ValueError) as e:
                value = type(e).__name__
            finally:
                ledger.close()
            rows.append([value, service.calls, len(service.effects)])
        assert rows == [
            ["SimulatedCrash", 1, 1],
            ["accepted:book", 2, 1],
            ["ValueError", 2, 1],
        ]
        return rows


if __name__ == "__main__":
    print(json.dumps(trace()))
