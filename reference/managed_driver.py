"""Provider-side durable fencing for the single-host lifecycle driver.

No PostgreSQL credentials. One trusted shared volume; one isolated executor
container can pump all ready journals. Not a remote container provisioner.
"""
import argparse
import sqlite3
import time
import uuid
from contextlib import contextmanager, closing
from pathlib import Path

from sandbox_pool import LocalProjectDriver, LeaseLost, RESOURCE
from manifest_cas import key


class DriverRegistry:
    def __init__(self, root, initialize=False):
        root=Path(root)
        if initialize:
            root.mkdir(parents=True,exist_ok=True)
        path=root/"driver.sqlite3"
        if not initialize and not path.is_file():
            raise ValueError("driver registry missing")
        self.db=sqlite3.connect(str(path),timeout=15,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        try:
            self.driver=LocalProjectDriver(root/"resources")
            if initialize:
                self.db.execute("PRAGMA journal_mode=WAL")
                with self.tx():
                    self.db.execute("CREATE TABLE IF NOT EXISTS identity(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)")
                    self.db.execute("INSERT OR IGNORE INTO identity VALUES(1,?)",(uuid.uuid4().hex,))
                    self.db.execute("""CREATE TABLE IF NOT EXISTS resources(rid TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE,
                        identity TEXT, state TEXT NOT NULL CHECK(state IN ('ready','destroyed')),
                        lifecycle_epoch INTEGER NOT NULL, run_epoch INTEGER NOT NULL DEFAULT 0)""")
            self.identity=self.db.execute("SELECT value FROM identity WHERE id=1").fetchone()[0]
        except BaseException:
            self.db.close();raise

    def close(self): self.db.close()

    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK");raise

    def row(self,rid): return self.db.execute("SELECT * FROM resources WHERE rid=?",(rid,)).fetchone()

    def lifecycle(self,rid,run_id,epoch,action,expected=None):
        if not isinstance(rid,str) or not RESOURCE.fullmatch(rid) or type(epoch) is not int or epoch<1:
            raise ValueError("invalid lifecycle identity")
        key(run_id)
        with self.tx():
            row=self.row(rid)
            if row and (row["run_id"]!=run_id or epoch<row["lifecycle_epoch"]):
                raise LeaseLost("stale lifecycle claim")
            if action=="create" and expected is None:
                if row:
                    if row["state"]!="ready" or self.driver.inspect(rid)!=row["identity"]:
                        raise LeaseLost("retired or replaced resource")
                    identity=row["identity"]
                    self.db.execute("UPDATE resources SET lifecycle_epoch=? WHERE rid=?",(epoch,rid))
                else:
                    identity=self.driver.ensure(rid)
                    if self.driver.inspect(rid)!=identity:
                        raise ValueError("unconfirmed create")
                    self.db.execute("INSERT INTO resources(rid,run_id,identity,state,lifecycle_epoch) VALUES(?,?,?,'ready',?)",(rid,run_id,identity,epoch))
                return identity
            if action!="destroy" or not row or expected!=row["identity"] or epoch==row["lifecycle_epoch"] and row["state"]!="destroyed":
                raise ValueError("invalid destroy binding")
            if row["state"]=="ready":
                self.driver.destroy(rid,expected)
            if self.driver.inspect(rid) is not None:
                raise ValueError("unconfirmed destroy")
            self.db.execute("UPDATE resources SET state='destroyed',lifecycle_epoch=? WHERE rid=?",(epoch,rid))
            return None

    def _bound(self,rid,run_id,identity,epoch):
        row=self.row(rid)
        if (not row or row["state"]!="ready" or row["run_id"]!=run_id or row["identity"]!=identity
            or type(epoch) is not int or epoch<1 or epoch<row["run_epoch"]):
            raise LeaseLost("stale run or resource binding")
        return row

    def invoke(self,rid,run_id,identity,epoch,action,oid,*args):
        if action not in ("submit","lookup","cancel") or not isinstance(oid,str) or not oid.startswith(run_id+":"):
            raise ValueError("operation not scoped to run")
        # Persist the highest admitted epoch even when the action later fails.
        with self.tx():
            self._bound(rid,run_id,identity,epoch)
            self.db.execute("UPDATE resources SET run_epoch=? WHERE rid=?",(epoch,rid))
        with self.tx():
            self._bound(rid,run_id,identity,epoch)
            return self.driver.invoke(rid,identity,action,oid,*args)

    def pump(self):
        ids=[r[0] for r in self.db.execute("SELECT rid FROM resources WHERE state='ready' ORDER BY rid")]
        processed=0
        for rid in ids:
            with self.tx():
                row=self.row(rid)
                if row is None or row["state"]!="ready":
                    continue
                try:
                    result=self.driver.invoke(rid,row["identity"],"execute_one")
                except (ValueError,OSError,LeaseLost):
                    # Replaced/missing resource cannot be recreated by executor.
                    continue
                if result is not None: processed+=1
        return processed


def main():
    p=argparse.ArgumentParser();p.add_argument("--root",default="/spool");p.add_argument("--check",action="store_true");a=p.parse_args()
    with closing(DriverRegistry(a.root,initialize=not a.check)) as driver:
        if a.check: return
        while True:
            if not driver.pump(): time.sleep(.05)


if __name__=="__main__": main()
