"""Host-only durable command provider. One container per accepted command.

SQLite stores intent before daemon calls. An absent container after uncertain
create/start is unknown, never an invitation to recreate or restart it.
"""
import base64
import fcntl
import json
import os
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager,closing
from pathlib import Path

from command_contract import validate_command,MAX_COMMANDS,MAX_LOG
from docker_backend import EngineUnavailable,CID
from remote_sandbox import id_arg,OID,MAX_EPOCH
from sandbox_pool import LeaseLost
from workspace_tools import canonical,digest

TERMINAL=("completed","canceled","timed_out")
ACTIVE=("pending","creating","created","starting","running")


class CommandRegistry:
    def __init__(self,root,backend,capacity=2,initialize=False,clock=time.time):
        if type(capacity) is not int or not 1<=capacity<=16: raise ValueError("invalid capacity")
        self.root=Path(root).resolve();self.backend=backend;self.capacity=capacity;self.clock=clock
        if initialize:self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if not initialize and not (self.root/"commands.sqlite3").is_file(): raise ValueError("registry missing")
        self.db=sqlite3.connect(self.root/"commands.sqlite3",isolation_level=None,timeout=10);self.db.row_factory=sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            if initialize:
                self.db.execute("PRAGMA journal_mode=WAL")
                with self.tx():
                    self.db.execute("CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY CHECK(id=1),identity TEXT NOT NULL,image TEXT NOT NULL,capacity INTEGER NOT NULL)")
                    self.db.execute("INSERT OR IGNORE INTO config VALUES(1,?,?,?)",(uuid.uuid4().hex,backend.image,capacity))
                    self.db.execute("CREATE TABLE IF NOT EXISTS supervisor_status(id INTEGER PRIMARY KEY CHECK(id=1),seen REAL NOT NULL)")
                    self.db.execute("""CREATE TABLE IF NOT EXISTS resources(rid TEXT PRIMARY KEY,run_id TEXT NOT NULL UNIQUE,identity TEXT NOT NULL UNIQUE,
                        state TEXT NOT NULL CHECK(state IN ('ready','draining','destroyed')),lifecycle_epoch INTEGER NOT NULL,run_epoch INTEGER NOT NULL DEFAULT 0)""")
                    self.db.execute("""CREATE TABLE IF NOT EXISTS commands(oid TEXT PRIMARY KEY,rid TEXT NOT NULL REFERENCES resources(rid),
                        digest TEXT NOT NULL,payload TEXT NOT NULL,execution_id TEXT NOT NULL UNIQUE,state TEXT NOT NULL,
                        container_id TEXT UNIQUE,deadline REAL,cancel_requested INTEGER NOT NULL DEFAULT 0,stop_reason TEXT,
                        log BLOB NOT NULL DEFAULT X'',log_truncated INTEGER NOT NULL DEFAULT 0,exit_code INTEGER,oom INTEGER NOT NULL DEFAULT 0,
                        CHECK(state IN ('pending','creating','created','starting','running','completed','canceled','timed_out','unknown')))""")
            cfg=self.db.execute("SELECT identity,image,capacity FROM config WHERE id=1").fetchone()
            if not cfg or (cfg["image"],cfg["capacity"])!=(backend.image,capacity): raise ValueError("registry/image/capacity mismatch")
            self.identity=id_arg(cfg["identity"])
        except BaseException:self.close();raise

    def capabilities(self):
        row=self.db.execute("SELECT seen FROM supervisor_status WHERE id=1").fetchone()
        # Sample of the active supervisor and daemon/image reachability, not a
        # promise that a future execution or RPC will succeed.
        ready=bool(row and 0<=self.clock()-row[0]<=8)
        return {"contract":"project-command-v1","provider_id":self.identity,"image_id":self.backend.image,"capacity":self.capacity,"ready":ready}

    def close(self):self.db.close()
    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:yield;self.db.execute("COMMIT")
        except BaseException:self.db.execute("ROLLBACK");raise

    def resource(self,rid): return self.db.execute("SELECT * FROM resources WHERE rid=?",(rid,)).fetchone()
    def command(self,oid): return self.db.execute("SELECT * FROM commands WHERE oid=?",(oid,)).fetchone()
    def _name(self,row):return "agentcmd-"+self.identity+"-"+row["execution_id"]
    def _labels(self,row):return {"agent.command.provider":self.identity,"agent.command.resource":row["rid"],"agent.command.execution":row["execution_id"],"agent.command.digest":row["digest"]}
    def _inspect(self,row):
        x=self.backend.inspect(row["container_id"] or self._name(row))
        if x is not None:
            if (not CID.fullmatch(x["id"]) or (row["container_id"] is not None and x["id"]!=row["container_id"]) or x["image"]!=self.backend.image or
                not isinstance(x["labels"],dict) or any(x["labels"].get(k)!=v for k,v in self._labels(row).items())): raise LeaseLost("container identity mismatch")
        return x
    def _path(self,row):return self.root/"inputs"/row["execution_id"]
    def _materialize(self,row):
        payload=json.loads(row["payload"]);validate_command(payload)
        root=self._path(row);temp=root.with_suffix(".stage")
        root.parent.mkdir(mode=0o700,exist_ok=True)
        # pending means no daemon effect has been attempted yet.
        for p in (temp,root):
            if p.exists():shutil.rmtree(p)
        temp.mkdir(mode=0o755);temp.chmod(0o755)
        for f in payload["files"]:
            p=temp.joinpath(*f["path"].split("/"));p.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
            p.write_text(f["content"],encoding="utf-8");p.chmod(0o444)
        for directory in temp.rglob("*"):
            if directory.is_dir():directory.chmod(0o755)
        temp.rename(root)
        return root
    @staticmethod
    def _epoch(epoch):
        if type(epoch) is not int or not 1<=epoch<=MAX_EPOCH: raise ValueError("invalid epoch")

    def lifecycle(self,rid,run_id,epoch,action,expected=None):
        id_arg(rid);id_arg(run_id);self._epoch(epoch)
        with self.tx():
            r=self.resource(rid)
            if r and (r["run_id"]!=run_id or epoch<r["lifecycle_epoch"]): raise LeaseLost("stale lifecycle claim")
            if action=="create" and expected is None:
                if r:
                    if r["state"]!="ready":raise LeaseLost("resource retired")
                    self.db.execute("UPDATE resources SET lifecycle_epoch=? WHERE rid=?",(epoch,rid));return r["identity"]
                if self.db.execute("SELECT count(*) FROM resources WHERE state!='destroyed'").fetchone()[0]>=self.capacity: raise EngineUnavailable("provider capacity exhausted")
                identity=uuid.uuid4().hex
                self.db.execute("INSERT INTO resources(rid,run_id,identity,state,lifecycle_epoch) VALUES(?,?,?,'ready',?)",(rid,run_id,identity,epoch));return identity
            if action!="destroy" or not r or r["identity"]!=expected or (r["state"]=="ready" and epoch<=r["lifecycle_epoch"]): raise LeaseLost("invalid destroy binding")
            if r["state"]=="destroyed":return None
            rows=self.db.execute("SELECT * FROM commands WHERE rid=?",(rid,)).fetchall()
            if any(x["state"] not in TERMINAL for x in rows):raise LeaseLost("unresolved execution; no cleanup")
            self.db.execute("UPDATE resources SET state='draining',lifecycle_epoch=? WHERE rid=?",(epoch,rid))
        # Persist draining before touching the daemon. No new submissions.
        with self.tx():
            r=self.resource(rid)
            if r["lifecycle_epoch"]!=epoch:raise LeaseLost("stale cleanup")
            if r["state"]=="destroyed":return None
            for row in self.db.execute("SELECT * FROM commands WHERE rid=?",(rid,)).fetchall():
                if row["container_id"]:
                    x=self._inspect(row)
                    if x:
                        if x["status"] not in ("exited","created"):raise LeaseLost("container not stopped")
                        self.backend.remove(x["id"])
                        if self._inspect(row) is not None:raise EngineUnavailable("removal unconfirmed")
                path=self._path(row)
                if path.exists():shutil.rmtree(path)
                stage=path.with_suffix(".stage")
                if stage.exists():shutil.rmtree(stage)
            self.db.execute("UPDATE resources SET state='destroyed' WHERE rid=?",(rid,))

    def _bound(self,rid,run_id,identity,epoch):
        id_arg(rid);id_arg(run_id);id_arg(identity);self._epoch(epoch)
        r=self.resource(rid)
        if not r or r["run_id"]!=run_id or r["identity"]!=identity or r["state"]!="ready" or epoch<r["run_epoch"]:raise LeaseLost("stale resource access")

    def receipt(self,row):
        if row is None:return None
        return {"operation_id":row["oid"],"digest":row["digest"],"execution_id":row["execution_id"],"state":row["state"],
                "result":{"container_id":row["container_id"],"exit_code":row["exit_code"],"oom":bool(row["oom"]),
                          "log_b64":base64.b64encode(row["log"]).decode("ascii"),"log_truncated":bool(row["log_truncated"])}}

    def invoke(self,rid,run_id,identity,epoch,action,oid,*args):
        if not isinstance(oid,str) or not OID.fullmatch(oid) or not oid.startswith(run_id+":") or action not in ("submit","lookup","cancel"):raise ValueError("invalid command scope")
        if action!="lookup":
            sha,payload=args;validate_command(payload)
            if digest(payload)!=sha:raise ValueError("command digest mismatch")
        elif args:raise ValueError("invalid lookup")
        with self.tx():
            self._bound(rid,run_id,identity,epoch)
            self.db.execute("UPDATE resources SET run_epoch=? WHERE rid=?",(epoch,rid))
        with self.tx():
            self._bound(rid,run_id,identity,epoch);row=self.command(oid)
            if row and row["rid"]!=rid:raise LeaseLost("operation resource mismatch")
            if action=="lookup":return self.receipt(row)
            if row:
                if row["digest"]!=sha or row["payload"]!=canonical(payload):raise ValueError("operation conflict")
                if action=="cancel" and row["state"]=="pending":
                    self.db.execute("UPDATE commands SET state='canceled',cancel_requested=1 WHERE oid=?",(oid,))
                elif action=="cancel" and row["state"] in ACTIVE:self.db.execute("UPDATE commands SET cancel_requested=1 WHERE oid=?",(oid,))
            else:
                if self.db.execute("SELECT count(*) FROM commands WHERE rid=?",(rid,)).fetchone()[0]>=MAX_COMMANDS:raise ValueError("command limit")
                if self.db.execute("SELECT 1 FROM commands WHERE rid=? AND state NOT IN ('completed','canceled','timed_out')",(rid,)).fetchone():raise LeaseLost("resource has unresolved command")
                self.db.execute("INSERT INTO commands(oid,rid,digest,payload,execution_id,state,cancel_requested) VALUES(?,?,?,?,?,?,?)",
                    (oid,rid,sha,canonical(payload),uuid.uuid4().hex,"pending" if action=="submit" else "canceled",int(action=="cancel")))
            return self.receipt(self.command(oid))

    def _update(self,oid,**fields):
        # Internal constant column names only; transaction makes each phase durable.
        with self.tx():self.db.execute("UPDATE commands SET "+",".join(k+"=?" for k in fields)+" WHERE oid=?",(*fields.values(),oid))

    def _observe_logs(self,row):
        if row["log_truncated"]:return
        log,truncated=self.backend.logs(row["container_id"])
        if not log.startswith(row["log"]):
            # Rotation or changed output: freeze the last coherent prefix and
            # explicitly mark the rest incomplete instead of moving the cursor.
            self._update(row["oid"],log_truncated=1);return
        self._update(row["oid"],log=log[:MAX_LOG],log_truncated=int(truncated or len(log)>=MAX_LOG))

    def _step(self,row):
        oid,state=row["oid"],row["state"]
        if state=="pending":
            # Serialize pending->creating against pre-start cancellation. The
            # mount is prepared before the first externally visible effect.
            with self.tx():
                row=self.command(oid)
                if row["state"]!="pending":return
                path=self._materialize(row)
                self.db.execute("UPDATE commands SET state='creating' WHERE oid=?",(oid,))
            cid=self.backend.create(self._name(row),self._labels(row),path,json.loads(row["payload"])["command"])
            # Never trust create output alone. Next step checks actual identity.
            self._update(oid,container_id=cid)
            return
        x=self._inspect(row)
        if x is None:
            self._update(oid,state="unknown");return
        if state=="creating":
            if x["status"]!="created":self._update(oid,state="unknown");return
            self._update(oid,container_id=x["id"],state="created");return
        if state=="created":
            if x["status"]!="created":self._update(oid,state="unknown");return
            with self.tx():
                row=self.command(oid)
                if row["cancel_requested"]:
                    self.db.execute("UPDATE commands SET state='canceled' WHERE oid=?",(oid,));return
                self.db.execute("UPDATE commands SET state='starting',deadline=? WHERE oid=?",(self.clock()+json.loads(row["payload"])["timeout"],oid))
            self.backend.start(x["id"]);return
        if x["status"] not in ("running","exited"):
            # A start may have been delivered, even if inspection still says
            # created. Never issue a second start after the durable intent.
            self._update(oid,state="unknown");return
        if x["status"]=="exited":
            self._observe_logs(row)
            row=self.command(oid)
            terminal=row["stop_reason"] or "completed"
            self._update(oid,state=terminal,exit_code=x["exit_code"],oom=int(x["oom"]));return
        row=self.command(oid)
        reason=row["stop_reason"] or ("canceled" if row["cancel_requested"] else "timed_out" if self.clock()>=row["deadline"] else None)
        self._update(oid,state="running",stop_reason=reason)
        # A log RPC failure must not block cancellation/deadline enforcement.
        if reason:self.backend.kill(x["id"])
        else:self._observe_logs(row)

    def pump(self):
        # One host supervisor at a time; API requests never hold this lock.
        with open(self.root/"supervisor.lock","a") as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return 0
            rows=self.db.execute("SELECT * FROM commands WHERE state IN ('pending','creating','created','starting','running') ORDER BY rowid").fetchall()
            for row in rows:
                try:self._step(row)
                except EngineUnavailable:pass  # Durable intent; inspect again, no blind replay.
                except LeaseLost:self._update(row["oid"],state="unknown")
                except (OSError,ValueError,UnicodeError):self._update(row["oid"],state="unknown")
            last=self.db.execute("SELECT seen FROM supervisor_status WHERE id=1").fetchone()
            if not last or self.clock()-last[0]>=1 or self.clock()<last[0]:
                try:
                    if not self.backend.health():raise EngineUnavailable("image unavailable")
                    self.db.execute("INSERT INTO supervisor_status VALUES(1,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen",(self.clock(),))
                except EngineUnavailable:
                    self.db.execute("DELETE FROM supervisor_status WHERE id=1")
            return len(rows)
