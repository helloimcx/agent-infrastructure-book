"""Local-volume SQLite journal for the independent calculator executor.

No credentials or PostgreSQL dependency. Workers submit/query; a singleton
runner claims jobs. Loss of a running job is unknown, not automatic replay.
"""
import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

SUITE = "calculator-add-v1"
PATH = "src/calculator.py"
MAX_LOG = 2048
MAX_SOURCE = 2048


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def validate_payload(payload):
    if (not isinstance(payload, dict) or set(payload) != {"path", "version", "sha256", "content", "suite"}
        or payload["path"] != PATH or payload["suite"] != SUITE
        or type(payload["version"]) is not int or not 1 <= payload["version"] <= 129
        or not isinstance(payload["content"], str)):
        raise ValueError("invalid snapshot")
    data = payload["content"].encode("utf-8")
    if len(data) > MAX_SOURCE or b"\0" in data or payload["sha256"] != hashlib.sha256(data).hexdigest():
        raise ValueError("invalid snapshot digest or size")


def make_result(payload, status, log="", exit_code=None):
    return {"status":status, "ok":status=="passed", "path":payload["path"], "version":payload["version"],
            "sha256":payload["sha256"], "suite":payload["suite"], "log":log[:MAX_LOG], "exit_code":exit_code}


class Journal:
    filename = "journal.sqlite3"
    validate = staticmethod(validate_payload)
    make = staticmethod(make_result)

    def __init__(self, directory, initialize=False):
        path = Path(directory) / self.filename
        if not initialize and not path.is_file():
            raise ValueError("executor journal unavailable")
        self.db = sqlite3.connect(str(path), timeout=5, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA busy_timeout=5000")
            if initialize:
                self.db.execute("PRAGMA journal_mode=WAL")
                with self.tx():
                    self.db.execute("CREATE TABLE IF NOT EXISTS identity (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)")
                    self.db.execute("INSERT OR IGNORE INTO identity VALUES(1,?)",(uuid.uuid4().hex,))
                    self.db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                        operation_id TEXT PRIMARY KEY, digest TEXT NOT NULL, payload TEXT NOT NULL,
                        execution_id TEXT UNIQUE NOT NULL, state TEXT NOT NULL,
                        cancel_requested INTEGER NOT NULL DEFAULT 0, log TEXT NOT NULL DEFAULT '',
                        result TEXT)""")
            self.identity = self.db.execute("SELECT value FROM identity WHERE id=1").fetchone()[0]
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

    def _check(self, oid, sha, payload):
        self.validate(payload)
        if not isinstance(oid,str) or not re.fullmatch(r"[A-Za-z0-9:_-]{1,160}",oid) or sha!=digest(payload):
            raise ValueError("invalid operation binding")

    def _row(self, oid):
        return self.db.execute("SELECT * FROM jobs WHERE operation_id=?",(oid,)).fetchone()

    def _observation(self,row):
        if row is None:
            return None
        payload = json.loads(row["payload"])
        result = json.loads(row["result"]) if row["result"] else self.make(payload,row["state"],row["log"])
        return {"operation_id":row["operation_id"],"digest":row["digest"],"execution_id":row["execution_id"],
                "state":row["state"],"result":result}

    def lookup(self,oid):
        return self._observation(self._row(oid))

    def submit(self,oid,sha,payload):
        self._check(oid,sha,payload)
        with self.tx():
            row = self._row(oid)
            if row is None:
                self.db.execute("INSERT INTO jobs(operation_id,digest,payload,execution_id,state) VALUES(?,?,?,?,'pending')",
                                (oid,sha,canonical(payload),uuid.uuid4().hex))
            elif row["digest"]!=sha or row["payload"]!=canonical(payload):
                raise ValueError("operation identity conflict")
            return self.lookup(oid)

    def cancel(self,oid,sha,payload):
        self._check(oid,sha,payload)
        with self.tx():
            row = self._row(oid)
            if row is None:
                self.db.execute("""INSERT INTO jobs(operation_id,digest,payload,execution_id,state,result)
                    VALUES(?,?,?,?,'canceled',?)""",(oid,sha,canonical(payload),uuid.uuid4().hex,
                    canonical(self.make(payload,"canceled"))))
            elif row["digest"]!=sha or row["payload"]!=canonical(payload):
                raise ValueError("operation identity conflict")
            elif row["state"]=="pending":
                self.db.execute("UPDATE jobs SET state='canceled',result=? WHERE operation_id=?",
                                (canonical(self.make(payload,"canceled")),oid))
            elif row["state"]=="running":
                self.db.execute("UPDATE jobs SET cancel_requested=1 WHERE operation_id=?",(oid,))
            return self.lookup(oid)

    def recover_running(self):
        # Call only while owning the singleton runner lock. No automatic replay.
        with self.tx():
            self.db.execute("UPDATE jobs SET state='unknown' WHERE state='running'")

    def claim(self):
        with self.tx():
            row = self.db.execute("SELECT * FROM jobs WHERE state='pending' ORDER BY rowid LIMIT 1").fetchone()
            if row is None:
                return None
            self.db.execute("UPDATE jobs SET state='running' WHERE operation_id=?",(row["operation_id"],))
            return row["operation_id"], json.loads(row["payload"])

    def canceled(self,oid):
        row = self._row(oid)
        return row is not None and bool(row["cancel_requested"])

    def log(self,oid,log):
        self.db.execute("UPDATE jobs SET log=? WHERE operation_id=? AND state='running'",(log[:MAX_LOG],oid))

    def finish(self,oid,result):
        with self.tx():
            row=self._row(oid)
            if row is None or row["state"]!="running":
                raise ValueError("job not running")
            state="canceled" if result["status"]=="canceled" else "completed"
            self.db.execute("UPDATE jobs SET state=?,result=?,log=? WHERE operation_id=?",
                            (state,canonical(result),result["log"][:MAX_LOG],oid))

