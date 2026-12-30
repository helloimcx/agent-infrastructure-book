"""Kill a local Runtime process after a durable provider fixture commits.

Two SQLite files, actual local processes, injected logical clock. The provider
is the existing fixed read-only fixture, not a real cloud Sandbox or a command.
"""
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from remote_agent import FixtureProvider, RemoteStore, step


def old_worker(run_db, provider_db, ready):
    with closing(RemoteStore(run_db, lambda: 100)) as store, closing(
        FixtureProvider(provider_db, lambda: 100, duration=5)
    ) as provider:
        def hold_after_dispatch():
            Path(ready).write_text("provider committed", encoding="utf-8")
            time.sleep(60)
            raise RuntimeError("parent did not kill worker")
        if not step(store, provider, "old-process", ttl=10, after_dispatch=hold_after_dispatch):
            raise RuntimeError("nothing claimed")


class LookupOnlyProvider(FixtureProvider):
    def start(self, operation_id, digest):
        # Exit instead of allowing the step's Exception handler to mask an
        # unexpected fresh dispatch. A successful replacement must query only.
        raise SystemExit("replacement attempted a new start")


def replacement_worker(run_db, provider_db):
    with closing(RemoteStore(run_db, lambda: 110)) as store, closing(
        LookupOnlyProvider(provider_db, lambda: 110, duration=5)
    ) as provider:
        if not step(store, provider, "replacement-process", ttl=10):
            raise RuntimeError("nothing claimed on takeover")


def provider_rows(path):
    # Independent observation; unlike lookup(), this does not advance the fixture clock.
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT op,id,state FROM executions ORDER BY op").fetchall()


def run_demo():
    with tempfile.TemporaryDirectory(prefix="miniagent-takeover-") as directory:
        root = Path(directory)
        run_db = root / "run.db"
        provider_db = root / "provider.db"
        ready = root / "ready"
        with closing(RemoteStore(run_db, lambda: 100)) as store:
            rid, _ = store.submit_task("r1-remote", "probe")
        script = str(Path(__file__).resolve())
        child = subprocess.Popen(
            [sys.executable, script, "--old", str(run_db), str(provider_db), str(ready)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 10
            while not ready.is_file():
                if child.poll() is not None:
                    raise RuntimeError("old process exited early: " + child.communicate()[1])
                if time.monotonic() >= deadline:
                    raise TimeoutError("provider dispatch did not commit")
                time.sleep(.02)
            with closing(RemoteStore(run_db, lambda: 100)) as observer:
                before = observer.task(rid)
            rows_before = provider_rows(provider_db)
            child.kill()
            child.communicate(timeout=5)
            killed = child.returncode != 0
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)

        subprocess.run([sys.executable, script, "--replacement", str(run_db), str(provider_db)],
                       check=True, capture_output=True, text=True, timeout=10)
        with closing(RemoteStore(run_db, lambda: 110)) as observer:
            after = observer.task(rid)
            events = [list(e) for e in observer.events(rid)]
        rows_after = provider_rows(provider_db)
        return {
            "old_process_killed": killed,
            "before_takeover": [before["state"], before["operation_state"], before["epoch"],
                                before["execution_id"]],
            "provider_rows_before": len(rows_before),
            "after_takeover": [after["state"], after["operation_state"], after["epoch"],
                               after["result"]],
            "provider_rows_after": len(rows_after),
            "same_execution": len(rows_before) == len(rows_after) == 1
                and rows_before[0][:2] == rows_after[0][:2]
                and rows_after[0][1] == after["execution_id"],
            "events": events,
        }


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--old":
        old_worker(*sys.argv[2:])
    elif len(sys.argv) == 4 and sys.argv[1] == "--replacement":
        replacement_worker(*sys.argv[2:])
    elif len(sys.argv) == 1:
        print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
    else:
        raise SystemExit("invalid demo arguments")
