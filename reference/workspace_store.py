"""Transactional, Run-scoped text workspace; no host paths or external execution."""
from contextlib import closing
from dataclasses import asdict, dataclass

from psycopg.types.json import Jsonb
from harness_store import HarnessProfile, HarnessStore, initialize_harness
from pg_store import open_db
from unified_store import Profile, PARKED
from workspace_tools import (MAX_FILES, MAX_VERSION, binding, canonical, content_digest,
                             digest, dispatch, REGISTRY, valid_text)

SEED_PATH = "src/calculator.py"
SEED_CONTENT = "def add(a, b):\n    return a - b\n"
FIXED_CONTENT = "def add(a, b):\n    return a + b\n"


@dataclass(frozen=True)
class WorkspaceProfile(HarnessProfile):
    contract: str = "transactional-workspace-v1"

    def __post_init__(self):
        config = asdict(self)
        config["contract"] = "fixed-probe-v1"
        Profile(**config)
        if self.contract != "transactional-workspace-v1" or self.provider_mode != "fixture":
            raise ValueError("workspace profile requires the local transactional tool boundary")


DDL = (
    """CREATE TABLE IF NOT EXISTS workspace_intents (
       operation_id text PRIMARY KEY REFERENCES harness_operations(operation_id),
       tool_name text NOT NULL, arguments jsonb NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS workspace_revisions (
       run_id text NOT NULL REFERENCES runs(id), path text NOT NULL,
       version integer NOT NULL CHECK(version BETWEEN 1 AND 129),
       sha256 text NOT NULL, content text NOT NULL CHECK(octet_length(content)<=2048),
       operation_id text UNIQUE REFERENCES workspace_intents(operation_id),
       PRIMARY KEY(run_id,path,version))""",
    """CREATE TABLE IF NOT EXISTS workspace_reconciliations (
       run_id text PRIMARY KEY REFERENCES runs(id), epoch bigint NOT NULL, reason text NOT NULL,
       created_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
)


def check_profile(profile, schema):
    if not isinstance(profile, WorkspaceProfile) or schema in ("agent_demo","agent_unified","agent_harness","public"):
        raise ValueError("dedicated workspace schema and profile required")


def initialize_workspace(dsn, profile, schema="agent_workspace"):
    check_profile(profile, schema)
    initialize_harness(dsn, profile, schema)
    with closing(open_db(dsn, schema)) as db, db.transaction():
        for statement in DDL:
            db.execute(statement)


class WorkspaceContext:
    """A bound capability used only while the owner holds the run row lock."""
    def __init__(self, db, run_id, operation_id):
        self.db, self.run_id, self.operation_id = db, run_id, operation_id

    def read(self, path, version=None):
        row = self.db.execute("""SELECT version,sha256,content FROM workspace_revisions
            WHERE run_id=%s AND path=%s AND (%s::integer IS NULL OR version=%s::integer)
            ORDER BY version DESC LIMIT 1""", (self.run_id,path,version,version)).fetchone()
        return dict(zip(("version","sha256","content"),row)) if row else None

    def write(self, path, expected, content):
        current = self.read(path)
        version = current["version"] if current else 0
        if version != expected:
            return {"ok": False,"error":"version_conflict","path":path,"current_version":version}
        if version >= MAX_VERSION:
            return {"ok":False,"error":"revision_limit","path":path}
        if version == 0:
            count = self.db.execute("SELECT count(DISTINCT path) FROM workspace_revisions WHERE run_id=%s",
                                    (self.run_id,)).fetchone()[0]
            if count >= MAX_FILES:
                return {"ok":False,"error":"file_limit","path":path}
        version += 1
        sha = content_digest(content)
        self.db.execute("""INSERT INTO workspace_revisions(run_id,path,version,sha256,content,operation_id)
            VALUES(%s,%s,%s,%s,%s,%s)""",(self.run_id,path,version,sha,content,self.operation_id))
        return {"ok":True,"path":path,"version":version,"sha256":sha}


class WorkspaceStore(HarnessStore):
    local_registry = REGISTRY
    context_type = WorkspaceContext

    def __init__(self, dsn, profile, schema="agent_workspace"):
        check_profile(profile, schema)
        super().__init__(dsn, profile, schema)
        try:
            self.db.execute("SELECT 1 FROM workspace_revisions LIMIT 1")
            self.db.execute("SELECT 1 FROM workspace_intents LIMIT 1")
            self.db.execute("SELECT 1 FROM workspace_reconciliations LIMIT 1")
        except BaseException:
            self.close()
            raise

    def submit_task(self, key, goal, require_approval=False):
        with self.db.transaction():
            rid, created = super().submit_task(key, goal, require_approval)
            if created:
                self.db.execute("""INSERT INTO workspace_revisions(run_id,path,version,sha256,content)
                    VALUES(%s,%s,1,%s,%s)""",(rid,SEED_PATH,content_digest(SEED_CONTENT),SEED_CONTENT))
            return rid, created

    def _task_projection(self, rid):
        task = super()._task_projection(rid)
        if task is None:
            return None
        files = self.db.execute("""SELECT DISTINCT ON (path) path,version,sha256,content
            FROM workspace_revisions WHERE run_id=%s ORDER BY path,version DESC""",(rid,)).fetchall()
        task["workspace"] = {"files":[dict(zip(("path","version","sha256","content"),f)) for f in files]}
        names = dict(self.db.execute("""SELECT i.operation_id,i.tool_name FROM workspace_intents i
            JOIN harness_operations o USING(operation_id) WHERE o.run_id=%s""",(rid,)).fetchall())
        for op in task["operations"]:
            op["tool_name"] = names.get(op["operation_id"])
        audit = self.db.execute("SELECT epoch,reason FROM workspace_reconciliations WHERE run_id=%s",(rid,)).fetchone()
        if audit:
            task["reconciliation"] = {"action":"abort","epoch":audit[0],"reason":audit[1]}
        return task

    def _plan_operation(self, lease, round_no, position, call):
        name, args, sha = binding(call,self.local_registry)
        oid = f"{lease.run_id}:{round_no}:{position}"
        self.db.execute("""INSERT INTO harness_operations(operation_id,run_id,round_no,position,call_id,digest,provider,state)
            VALUES(%s,%s,%s,%s,%s,%s,%s,'planned')""",
            (oid,lease.run_id,round_no,position,call["id"],sha,self.provider_identity))
        self.db.execute("INSERT INTO workspace_intents VALUES(%s,%s,%s)", (oid,name,Jsonb(args)))

    def execute_local(self, lease, state, after_effect=lambda:None):
        # Local effects, result, event and checkpoint advancement share one
        # transaction. Never mark dispatching or invoke an external provider.
        with self.db.transaction():
            self._owned(lease,state)
            invalid = self.db.execute("""SELECT 1 FROM harness_operations WHERE run_id=%s
                AND state IN ('dispatching','running','unknown') LIMIT 1""",(lease.run_id,)).fetchone()
            if invalid:
                self.park(lease,"workspace_invalid_state",state)
                return
            if state == "cancel_requested":
                self.db.execute("UPDATE harness_operations SET state='canceled' WHERE run_id=%s AND state='planned'",(lease.run_id,))
                self._advance(lease,state)
                return
            phase = self.db.execute("SELECT phase FROM checkpoints WHERE run_id=%s",(lease.run_id,)).fetchone()[0]
            if phase != "tool":
                raise ValueError("local execution requires tool checkpoint")
            row = self.db.execute("""SELECT o.operation_id,o.digest,o.provider,i.tool_name,i.arguments
                FROM harness_operations o LEFT JOIN workspace_intents i USING(operation_id)
                WHERE o.run_id=%s AND o.state='planned' ORDER BY o.round_no,o.position LIMIT 1""",
                (lease.run_id,)).fetchone()
            if not row:
                self._advance(lease,state)
                return
            oid, sha, identity, name, args = row
            try:
                if identity != self.provider_identity or name not in self.local_registry or sha != digest({"tool":name,"arguments":args}):
                    raise ValueError("binding mismatch")
                self.local_registry[name].validate(args)
            except (ValueError, TypeError, UnicodeError):
                self.db.execute("UPDATE harness_operations SET state='unknown' WHERE operation_id=%s",(oid,))
                self.park(lease,"workspace_invalid_binding",state)
                return
            result = dispatch(name,args,self.context_type(self.db,lease.run_id,oid),self.local_registry)
            after_effect()  # deterministic crash injection before committing the effect
            output = canonical(result)
            self.db.execute("""UPDATE harness_operations SET state='completed',execution_id=%s,output=%s
                WHERE operation_id=%s""",(oid,output,oid))
            self._event(lease.run_id,"workspace_tool_committed",lease.epoch)
            self._advance(lease,state)

    def prepare(self, lease, state):
        raise RuntimeError("workspace operations are local transactions, not provider RPCs")

    def observe(self, lease, oid, obs):
        raise RuntimeError("workspace operations do not accept external observations")

    def abort_parked(self, rid, epoch, reason):
        """Operator-only terminal resolution; no replay, no refund, no rollback."""
        if type(epoch) is not int or epoch < 1 or not valid_text(reason,256) or not reason.strip():
            raise ValueError("expected positive epoch and nonempty bounded reason")
        with self.db.transaction():
            row = self.db.execute("SELECT state,epoch FROM runs WHERE id=%s FOR UPDATE",(rid,)).fetchone()
            if row is None:
                raise ValueError("run not found")
            old = self.db.execute("SELECT epoch,reason FROM workspace_reconciliations WHERE run_id=%s",(rid,)).fetchone()
            if row == ("canceled",epoch) and old == (epoch,reason):
                return False
            if row != (PARKED,epoch) or old:
                raise ValueError("parked run/epoch mismatch")
            if self.db.execute("""SELECT 1 FROM harness_operations WHERE run_id=%s
                AND state IN ('dispatching','running') LIMIT 1""",(rid,)).fetchone():
                raise ValueError("unexpected active external operation; abort forbidden")
            self.db.execute("UPDATE harness_operations SET state='canceled' WHERE run_id=%s AND state='planned'",(rid,))
            self.db.execute("INSERT INTO workspace_reconciliations(run_id,epoch,reason) VALUES(%s,%s,%s)",(rid,epoch,reason))
            self._event(rid,"workspace_operator_abort",epoch)
            self._finish(rid,epoch,"canceled")
            return True

