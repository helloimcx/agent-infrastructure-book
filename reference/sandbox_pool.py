"""Durable single-host Sandbox lifecycle experiment, not a cloud provisioner.

The manager serializes driver operations under SQLite BEGIN IMMEDIATE. A slot
has exactly one assignment in its lifetime; reclamation is destroy/replenish.
The driver contract requires idempotent ensure/destroy for a stable resource key.
"""
import math
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from manifest_cas import key
from manifest_diff import import_report
from project_journal import ProjectJournal
from project_runner import run_project
from project_manifest import REPORT, make_result, validate_manifest
from workspace_tools import digest

RESOURCE = re.compile(r"[a-f0-9]{32}")


class LeaseLost(RuntimeError):
    pass


@dataclass(frozen=True)
class Lease:
    resource_id: str
    tenant: str
    request_id: str
    epoch: int


class LifecycleDriver(Protocol):
    identity: str
    def ensure(self, resource_id: str) -> str: ...
    def inspect(self, resource_id: str) -> str | None: ...
    def destroy(self, resource_id: str, identity: str | None) -> None: ...
    def invoke(self, resource_id: str, identity: str, action: str, *args): ...


class LocalProjectDriver:
    """One trusted local directory/journal per slot, fixed Stage 20 test suite.

    Executes via a real subprocess, but does not provide a security sandbox.
    All access must go through one manager database; no independent runner.
    """
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.identity = "local-project:" + str(self.root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _path(self, rid):
        if not isinstance(rid, str) or not RESOURCE.fullmatch(rid):
            raise ValueError("invalid resource ID")
        return self.root / rid

    def ensure(self, rid):
        path = self._path(rid)
        path.mkdir(mode=0o700, exist_ok=True)
        with closing(ProjectJournal(path, initialize=True)) as journal:
            return journal.identity

    def inspect(self, rid):
        path = self._path(rid)
        if not path.exists():
            return None
        with closing(ProjectJournal(path)) as journal:
            return journal.identity

    def destroy(self, rid, identity):
        path = self._path(rid)
        if not path.exists():
            self.cleanup_retired(rid)
            return
        # Do not delete a different journal after out-of-band replacement.
        # In the local lab the root is exclusively owned by this manager.
        if identity is not None and self.inspect(rid) != identity:
            raise ValueError("resource identity mismatch; manual reconciliation required")
        # Atomic rename separates the visible resource from cleanup. On a
        # crash after rename, a retry removes the same retired directory.
        retired = self.root / (rid + ".retired")
        if retired.exists():
            raise ValueError("two resource generations present")
        path.rename(retired)
        shutil.rmtree(retired)

    def cleanup_retired(self, rid):
        retired = self.root / (rid + ".retired")
        if retired.exists():
            shutil.rmtree(retired)

    def invoke(self, rid, identity, action, *args):
        with closing(ProjectJournal(self._path(rid))) as journal:
            if journal.identity != identity:
                raise LeaseLost("journal identity changed")
            if action in ("submit", "lookup", "cancel"):
                return getattr(journal, action)(*args)
            if action != "execute_one" or args:
                raise ValueError("unknown driver action")
            # Previous manager may have died after claim. Never replay running.
            journal.recover_running()
            job = journal.claim()
            if job is None:
                return None
            oid, payload = job
            try:
                result = run_project(payload, lambda: journal.canceled(oid), lambda log: journal.log(oid, log))
            except (ValueError, OSError, UnicodeError):
                result = make_result(payload, "executor_error")
            journal.finish(oid, result)
            return journal.lookup(oid)


class SandboxPool:
    def __init__(self, database, driver, cas, capacity=2, clock=time.time):
        if type(capacity) is not int or not 1 <= capacity <= 32:
            raise ValueError("invalid capacity")
        self.driver, self.cas, self.capacity, self.clock = driver, cas, capacity, clock
        self.db = sqlite3.connect(str(database), isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            with self.tx():
                self.db.execute("CREATE TABLE IF NOT EXISTS pool_config(id INTEGER PRIMARY KEY CHECK(id=1), capacity INTEGER NOT NULL, driver TEXT NOT NULL, cas TEXT NOT NULL)")
                binding = (capacity, driver.identity, str(cas.root.resolve()))
                self.db.execute("INSERT OR IGNORE INTO pool_config VALUES(1,?,?,?)", binding)
                if tuple(self.db.execute("SELECT capacity,driver,cas FROM pool_config WHERE id=1").fetchone()) != binding:
                    raise ValueError("pool capacity and storage binding must match persisted configuration")
                self.db.execute("""CREATE TABLE IF NOT EXISTS slots(
                    resource_id TEXT PRIMARY KEY, identity TEXT UNIQUE, state TEXT NOT NULL
                    CHECK(state IN ('provisioning','ready','leased','draining','destroyed')),
                    tenant TEXT, request_id TEXT, epoch INTEGER NOT NULL DEFAULT 0, deadline REAL, head_ref TEXT,
                    UNIQUE(tenant,request_id))""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS report_imports(
                    resource_id TEXT NOT NULL, operation_id TEXT NOT NULL, base_ref TEXT NOT NULL,
                    new_ref TEXT NOT NULL, PRIMARY KEY(resource_id,operation_id))""")
        except BaseException:
            self.db.close()
            raise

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

    def _now(self):
        now = self.clock()
        if not math.isfinite(now):
            raise ValueError("invalid clock")
        return now

    def _ttl(self, ttl):
        if type(ttl) not in (int, float) or not math.isfinite(ttl) or not 1 <= ttl <= 3600:
            raise ValueError("invalid lease TTL")
        return ttl

    def _expire(self):
        self.db.execute("UPDATE slots SET state='draining' WHERE state='leased' AND deadline<=?", (self._now(),))

    def reconcile(self):
        """Retry unclear effects using the same resource identity. Never silently replace."""
        with self.tx():
            self._expire()
            active = self.db.execute("SELECT count(*) FROM slots WHERE state!='destroyed'").fetchone()[0]
            for _ in range(self.capacity - active):
                self.db.execute("INSERT INTO slots(resource_id,state) VALUES(?,'provisioning')", (uuid.uuid4().hex,))
        ids = [row[0] for row in self.db.execute("SELECT resource_id FROM slots WHERE state IN ('provisioning','draining') ORDER BY rowid")]
        failures = []
        for rid in ids:
            try:
                with self.tx():
                    row = self._row(rid)
                    if row["state"] == "provisioning":
                        identity = self.driver.ensure(rid)
                        if not identity or self.driver.inspect(rid) != identity:
                            raise ValueError("unconfirmed provision")
                        self.db.execute("UPDATE slots SET identity=?,state='ready' WHERE resource_id=?", (identity, rid))
                    elif row["state"] == "draining":
                        self.driver.destroy(rid, row["identity"])
                        if self.driver.inspect(rid) is not None:
                            raise ValueError("unconfirmed destruction")
                        self.db.execute("UPDATE slots SET state='destroyed' WHERE resource_id=?", (rid,))
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                # Never promote uncertainty to ready/destroyed. Caller can retry.
                failures.append((rid, type(exc).__name__))
        return failures

    def _row(self, rid):
        return self.db.execute("SELECT * FROM slots WHERE resource_id=?", (rid,)).fetchone()

    def _lease(self, row):
        return Lease(row["resource_id"], row["tenant"], row["request_id"], row["epoch"])

    def acquire(self, tenant, request_id, ttl=60):
        key(tenant); key(request_id); self._ttl(ttl)
        with self.tx():
            self._expire()
            prior = self.db.execute("SELECT * FROM slots WHERE tenant=? AND request_id=?", (tenant, request_id)).fetchone()
            if prior is not None:
                if prior["state"] != "leased":
                    # A lost Run cannot recover on a new journal implicitly.
                    raise LeaseLost("request permanently retired")
                lease = self._lease(prior)
                self._owned(lease)
                return lease
            row = self.db.execute("SELECT * FROM slots WHERE state='ready' ORDER BY rowid LIMIT 1").fetchone()
            if row is None:
                return None
            if self.driver.inspect(row["resource_id"]) != row["identity"]:
                # Fail closed; never repair a previously published identity.
                self.db.execute("UPDATE slots SET state='draining' WHERE resource_id=?", (row["resource_id"],))
                return None
            self.db.execute("UPDATE slots SET state='leased',tenant=?,request_id=?,epoch=epoch+1,deadline=? WHERE resource_id=?",
                            (tenant, request_id, self._now()+ttl, row["resource_id"]))
            return self._lease(self._row(row["resource_id"]))

    def _owned(self, lease):
        if not isinstance(lease, Lease):
            raise LeaseLost("lease required")
        row = self._row(lease.resource_id)
        if (row is None or row["state"] != "leased" or self._lease(row) != lease
                or row["deadline"] <= self._now()):
            raise LeaseLost("lease expired, retired, or mismatched")
        if self.driver.inspect(lease.resource_id) != row["identity"]:
            raise LeaseLost("resource unavailable or replaced")
        return row

    def renew(self, lease, ttl=60):
        self._ttl(ttl)
        with self.tx():
            self._owned(lease)
            self.db.execute("UPDATE slots SET deadline=? WHERE resource_id=?", (self._now()+ttl, lease.resource_id))

    def release(self, lease):
        # Idempotent release for this assignment; expiry also permits cleanup.
        with self.tx():
            row = self._row(lease.resource_id)
            if row is None or self._lease(row) != lease:
                raise LeaseLost("release identity mismatch")
            if row["state"] == "leased":
                self.db.execute("UPDATE slots SET state='draining' WHERE resource_id=?", (lease.resource_id,))
            elif row["state"] not in ("draining", "destroyed"):
                raise LeaseLost("invalid release state")

    def publish_head(self, lease, expected_ref, payload):
        """CAS the authoritative pointer; blob writes can leave safe unreferenced objects."""
        with self.tx():
            row = self._owned(lease)
            if row["head_ref"] != expected_ref:
                raise ValueError("head conflict")
            validate_manifest(payload)
            previous = self.cas.get(lease.tenant,expected_ref)["files"] if expected_ref is not None else []
            old = {f["path"]:f for f in previous}
            new = {f["path"]:f for f in payload["files"]}
            if set(old)-set(new) or old.get(REPORT)!=new.get(REPORT):
                raise ValueError("deletion or reserved report edit")
            for path,item in new.items():
                prior=old.get(path)
                if item != prior and item["version"] != (prior["version"]+1 if prior else 1):
                    raise ValueError("head version must advance exactly once")
            ref = self.cas.put(lease.tenant, payload)
            self._owned(lease)
            self.db.execute("UPDATE slots SET head_ref=? WHERE resource_id=?", (ref,lease.resource_id))
            return ref

    def head(self, lease):
        with self.tx():
            return self._owned(lease)["head_ref"]

    def import_execution_report(self, lease, oid, base_ref):
        """Read trusted journal receipt, verify snapshot, atomically CAS head and import ledger."""
        with self.tx():
            row = self._owned(lease)
            prior = self.db.execute("SELECT base_ref,new_ref FROM report_imports WHERE resource_id=? AND operation_id=?",
                                    (lease.resource_id,oid)).fetchone()
            if prior is not None:
                if prior["base_ref"] != base_ref:
                    raise ValueError("import replay conflict")
                return prior["new_ref"]  # Historical committed result, not necessarily current head.
            if row["head_ref"] != base_ref:
                raise ValueError("head conflict")
            payload = self.cas.get(lease.tenant,base_ref)
            receipt = self.driver.invoke(lease.resource_id,row["identity"],"lookup",oid)
            if (not receipt or receipt["operation_id"] != oid or receipt["state"] != "completed"
                    or receipt["digest"] != digest(payload)):
                raise ValueError("unconfirmed or mismatched execution")
            updated = import_report(payload,payload,receipt["result"])
            ref = self.cas.put(lease.tenant,updated)
            self._owned(lease)
            self.db.execute("UPDATE slots SET head_ref=? WHERE resource_id=?", (ref,lease.resource_id))
            self.db.execute("INSERT INTO report_imports VALUES(?,?,?,?)", (lease.resource_id,oid,base_ref,ref))
            return ref

    def _invoke(self, lease, action, *args, expected_head=False):
        with self.tx():
            row = self._owned(lease)
            if action in ("submit", "cancel"):
                oid, manifest_ref = args
                if expected_head and row["head_ref"] != manifest_ref:
                    raise ValueError("head conflict")
                payload = self.cas.get(lease.tenant, manifest_ref)
                args = (oid, digest(payload), payload)
            result = self.driver.invoke(lease.resource_id, row["identity"], action, *args)
            if row["deadline"] <= self._now():
                # The driver effect may be durable even though admission expired.
                # Do not return it as an authorized receipt or replay it elsewhere.
                raise LeaseLost("lease expired during driver action")
            return result

    def submit(self, lease, oid, manifest_ref):
        return self._invoke(lease, "submit", oid, manifest_ref)

    def submit_head(self, lease, oid, manifest_ref):
        return self._invoke(lease, "submit", oid, manifest_ref, expected_head=True)

    def cancel(self, lease, oid, manifest_ref):
        return self._invoke(lease, "cancel", oid, manifest_ref)

    def lookup(self, lease, oid):
        return self._invoke(lease, "lookup", oid)

    def execute_one(self, lease):
        return self._invoke(lease, "execute_one")

    def states(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM slots ORDER BY rowid")]
