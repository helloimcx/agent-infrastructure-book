"""Opt-in fixed pure probe on an already allocated, trusted E2B sandbox.

No arbitrary command execution, no environment allocation, no model secrets.
The sandbox-local journal must not be edited, reset or shared with untrusted code.
"""
import argparse
import hashlib
import json
import re
import shlex
from remote_agent import COMMAND, Observation

# This fixed program runs INSIDE the explicitly selected sandbox.
# No goal, prompt, model output or arbitrary command is interpolated.
SUPERVISOR = r'''
import json, os, platform, re, sqlite3, sys
from pathlib import Path

namespace, action, op, digest = sys.argv[1:]
if not re.fullmatch(r"[a-f0-9]{32}", namespace):
    raise ValueError("invalid namespace")
root = Path.home() / ".agent-book-probe"
path = root / (namespace + ".db")
if action == "init":
    root.mkdir(mode=0o700, exist_ok=True)
    # Explicit initialization only: never recreate a lost journal implicitly.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    db = sqlite3.connect(path)
    db.executescript("""
      CREATE TABLE meta(namespace TEXT PRIMARY KEY);
      CREATE TABLE ops(op TEXT PRIMARY KEY, digest TEXT NOT NULL,
        execution_id TEXT NOT NULL, state TEXT NOT NULL, output TEXT NOT NULL);
    """)
    db.execute("INSERT INTO meta VALUES (?)", (namespace,))
    db.commit()
    db.close()
    print(json.dumps({"ready": True}))
    sys.exit(0)

db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
try:
    db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT namespace FROM meta").fetchone() != (namespace,):
        raise ValueError("journal identity mismatch")
    if action == "check":
        result = {"ready": True}
    else:
        if not re.fullmatch(r"[a-f0-9]{32}:probe", op):
            raise ValueError("invalid operation id")
        row = db.execute("SELECT digest,execution_id,state,output FROM ops WHERE op=?", (op,)).fetchone()
        if action in ("start","cancel"):
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("invalid digest")
            if row is not None and row[0] != digest:
                raise ValueError("parameter mismatch")
            if row is None:
                import uuid
                # Fixed, side-effect-free probe only. This does not generalize to arbitrary processes.
                state = "completed" if action == "start" else "canceled"
                output = "sandbox-ok:" + platform.system() if action == "start" else ""
                db.execute("INSERT INTO ops VALUES (?,?,?,?,?)",
                           (op,digest,uuid.uuid4().hex,state,output))
                row = db.execute("SELECT digest,execution_id,state,output FROM ops WHERE op=?", (op,)).fetchone()
        elif action != "lookup":
            raise ValueError("unknown action")
        result = None if row is None else dict(zip(("execution_id","state","output"),row[1:]))
    db.execute("COMMIT")
    print(json.dumps(result))
except BaseException:
    if db.in_transaction:
        db.execute("ROLLBACK")
    raise
finally:
    db.close()
'''

class E2BOperationProvider:
    def __init__(self,sandbox_id,namespace,connect=None):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",sandbox_id):
            raise ValueError("invalid sandbox ID")
        if not re.fullmatch(r"[a-f0-9]{32}",namespace):
            raise ValueError("namespace must be 32 lowercase hex characters")
        self.sandbox_id=sandbox_id
        self.namespace=namespace
        self.identity="e2b-fixed-probe-v1:"+sandbox_id+":"+namespace
        if connect is None:
            from e2b import Sandbox
            connect=Sandbox.connect
        self.connect=connect

    def _rpc(self,action,op="",digest=""):
        if action not in ("init","check","start","lookup","cancel"):
            raise ValueError("invalid action")
        if action in ("start","lookup","cancel") and not re.fullmatch(r"[a-f0-9]{32}:probe",op):
            raise ValueError("invalid operation id")
        if action in ("start","cancel") and digest!=hashlib.sha256(COMMAND.encode()).hexdigest():
            raise ValueError("unsupported operation digest")
        sandbox=self.connect(self.sandbox_id)
        if sandbox.sandbox_id!=self.sandbox_id:
            raise ValueError("sandbox identity mismatch")
        command=shlex.join(["python3","-c",SUPERVISOR,self.namespace,action,op,digest])
        result=sandbox.commands.run(command,timeout=15)
        if result.exit_code!=0 or len(result.stdout)>8192:
            raise RuntimeError("invalid remote response")
        return json.loads(result.stdout)

    def initialize(self):
        if self._rpc("init")!={"ready":True}:
            raise RuntimeError("journal initialization failed")

    def check(self):
        if self._rpc("check")!={"ready":True}:
            raise RuntimeError("journal check failed")

    def observe(self,action,op,digest=""):
        data=self._rpc(action,op,digest)
        if data is None and action=="lookup":
            return None
        if (not isinstance(data,dict) or data.get("state") not in ("completed","canceled")
            or not isinstance(data.get("execution_id"),str) or not data["execution_id"]
            or not isinstance(data.get("output"),str)):
            raise RuntimeError("invalid observation")
        return Observation(data["execution_id"],data["state"],data["output"])

    def start(self,op,digest):
        return self.observe("start",op,digest)

    def lookup(self,op):
        return self.observe("lookup",op)

    def cancel(self,op,digest):
        return self.observe("cancel",op,digest)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sandbox-id",required=True)
    p.add_argument("--namespace",required=True)
    p.add_argument("--init-live",action="store_true")
    args=p.parse_args()
    if not args.init_live: p.error("explicit --init-live required")
    E2BOperationProvider(args.sandbox_id,args.namespace).initialize()
    print("Journal initialized. Keep the sandbox and namespace; operator owns cleanup.")

if __name__=="__main__": main()
