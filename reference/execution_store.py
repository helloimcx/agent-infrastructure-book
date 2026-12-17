"""Version-bound calculator execution: local Workspace + external journal."""
from contextlib import closing
from dataclasses import asdict, dataclass

from psycopg.types.json import Jsonb
from harness_store import HarnessStore
from pg_store import open_db
from remote_agent import Observation
from unified_store import Profile, PARKED
from workspace_store import WorkspaceProfile, WorkspaceStore, WorkspaceContext, initialize_workspace
from workspace_tools import (REGISTRY, ToolSpec, VERSION, binding, canonical, digest, version_arg, valid_text)
from execution_journal import PATH, SUITE, MAX_LOG, validate_payload

TEST_TOOL="workspace_test_calculator"


def test_args(args):
    if not isinstance(args,dict) or set(args)!={"expected_version"}:
        raise ValueError("expected version only")
    version_arg(args["expected_version"])


def no_local_execution(*_):
    raise RuntimeError("calculator suite must run in the independent executor")


EXEC_REGISTRY={**REGISTRY,TEST_TOOL:ToolSpec(
    "Run the fixed calculator add suite on src/calculator.py at the current expected version. "
    "Only a tiny arithmetic function is accepted; no shell or arbitrary Python.",
    {"expected_version":VERSION},("expected_version",),test_args,no_local_execution)}


@dataclass(frozen=True)
class ExecutionProfile(WorkspaceProfile):
    max_calls: int = 8
    contract: str = "isolated-calculator-v1"

    def __post_init__(self):
        config=asdict(self)
        config["contract"]="fixed-probe-v1"
        Profile(**config)
        if (self.contract!="isolated-calculator-v1" or self.provider_mode!="fixture" or self.mode!="scripted"
            or not self.provider_ref.startswith("calculator:") or len(self.provider_ref)!=43):
            raise ValueError("dedicated scripted calculator profile and journal identity required")


def check_profile(profile,schema):
    if not isinstance(profile,ExecutionProfile) or schema in ("agent_demo","agent_unified","agent_harness","agent_workspace","public"):
        raise ValueError("dedicated execution schema/profile required")


def initialize_execution(dsn,profile,schema="agent_execution"):
    check_profile(profile,schema)
    initialize_workspace(dsn,profile,schema)
    with closing(open_db(dsn,schema)) as db,db.transaction():
        db.execute("""CREATE TABLE IF NOT EXISTS execution_inputs (
            operation_id text PRIMARY KEY REFERENCES workspace_intents(operation_id),
            digest text NOT NULL, payload jsonb NOT NULL)""")


class ExecutionStore(WorkspaceStore):
    test_tool = TEST_TOOL
    registry = EXEC_REGISTRY
    validate_args = staticmethod(test_args)

    def provider_binding(self, provider):
        return "calculator:"+provider.identity

    def snapshot_projection(self, payload):
        return {k:payload[k] for k in ("path","version","sha256","suite")}

    def make_snapshot(self, lease, oid, args):
        current=WorkspaceContext(self.db,lease.run_id,oid).read(PATH)
        if current is None or current["version"]!=args["expected_version"]:
            return None, {"ok":False,"status":"version_conflict","current_version":current["version"] if current else 0,"path":PATH}
        return {"path":PATH,"suite":SUITE,**current}, None

    def validate_snapshot(self, payload, args):
        validate_payload(payload)
        if payload["version"]!=args["expected_version"]:
            raise ValueError("snapshot version mismatch")

    def __init__(self,dsn,profile,schema="agent_execution"):
        check_profile(profile,schema)
        super().__init__(dsn,profile,schema)
        try:
            self.db.execute("SELECT 1 FROM execution_inputs LIMIT 1")
        except BaseException:
            self.close()
            raise

    def _task_projection(self,rid):
        task=super()._task_projection(rid)
        if task is None:
            return None
        snapshots={oid:{"digest":sha,**self.snapshot_projection(payload)}
                   for oid,sha,payload in self.db.execute("""SELECT e.operation_id,e.digest,e.payload FROM execution_inputs e
                        JOIN harness_operations o USING(operation_id) WHERE o.run_id=%s""",(rid,)).fetchall()}
        for op in task["operations"]:
            if op["operation_id"] in snapshots:
                op["execution_input"]=snapshots[op["operation_id"]]
        return task

    def _plan_operation(self,lease,round_no,position,call):
        if call["function"]["name"]!=self.test_tool:
            return super()._plan_operation(lease,round_no,position,call)
        name,args,sha=binding(call,self.registry)
        oid=f"{lease.run_id}:{round_no}:{position}"
        self.db.execute("""INSERT INTO harness_operations(operation_id,run_id,round_no,position,call_id,digest,provider,state)
            VALUES(%s,%s,%s,%s,%s,%s,%s,'planned')""",
            (oid,lease.run_id,round_no,position,call["id"],sha,self.profile.provider_ref))
        self.db.execute("INSERT INTO workspace_intents VALUES(%s,%s,%s)",(oid,name,Jsonb(args)))

    def _complete_local_test_error(self,lease,oid,result):
        self.db.execute("UPDATE harness_operations SET state='completed',execution_id=%s,output=%s WHERE operation_id=%s",
                        (oid,canonical(result),oid))
        self._event(lease.run_id,"execution_precondition_failed",lease.epoch)
        self._advance(lease,"running")

    def prepare_next(self,lease,state):
        """One local transaction, or a durable external dispatch intent."""
        with self.db.transaction():
            self._owned(lease,state)
            if state=="cancel_requested":
                self.db.execute("UPDATE harness_operations SET state='canceled' WHERE run_id=%s AND state='planned'",(lease.run_id,))
            row=self.db.execute("""SELECT o.operation_id,o.digest,o.provider,o.state,i.tool_name,i.arguments
                FROM harness_operations o LEFT JOIN workspace_intents i USING(operation_id)
                WHERE o.run_id=%s AND o.state IN ('planned','dispatching','running')
                ORDER BY CASE o.state WHEN 'dispatching' THEN 0 WHEN 'running' THEN 1 ELSE 2 END,o.round_no,o.position LIMIT 1""",
                (lease.run_id,)).fetchone()
            if row is None or row[4]!=self.test_tool:
                super().execute_local(lease,state)
                return None
            oid,intent_sha,identity,opstate,name,args=row
            try:
                self.validate_args(args)
                if identity!=self.profile.provider_ref or intent_sha!=digest({"tool":name,"arguments":args}):
                    raise ValueError("intent binding")
            except (ValueError,TypeError):
                self.db.execute("UPDATE harness_operations SET state='unknown' WHERE operation_id=%s",(oid,))
                self.park(lease,"execution_invalid_intent",state)
                return None
            if opstate=="planned":
                payload,error=self.make_snapshot(lease,oid,args)
                if error is not None:
                    self._complete_local_test_error(lease,oid,error)
                    return None
                self.validate_snapshot(payload,args)
                sha=digest(payload)
                self.db.execute("INSERT INTO execution_inputs VALUES(%s,%s,%s)",(oid,sha,Jsonb(payload)))
                self.db.execute("UPDATE harness_operations SET state='dispatching' WHERE operation_id=%s",(oid,))
                self._event(lease.run_id,"execution_intent_committed",lease.epoch)
            else:
                saved=self.db.execute("SELECT digest,payload FROM execution_inputs WHERE operation_id=%s",(oid,)).fetchone()
                try:
                    if saved is None:
                        raise ValueError("missing snapshot")
                    sha,payload=saved
                    self.validate_snapshot(payload,args)
                    if sha!=digest(payload):
                        raise ValueError("snapshot binding")
                except (ValueError,TypeError):
                    self.db.execute("UPDATE harness_operations SET state='unknown' WHERE operation_id=%s",(oid,))
                    self.park(lease,"execution_invalid_snapshot",state)
                    return None
            return oid,sha,payload,opstate

    def observe_execution(self,lease,oid,sha,payload,obs):
        # Validate the provider receipt against the immutable snapshot.
        observation=None
        try:
            if (not isinstance(obs,dict) or obs["operation_id"]!=oid or obs["digest"]!=sha
                or not isinstance(obs["execution_id"],str) or not obs["execution_id"]):
                raise ValueError("wrong receipt")
            result=obs["result"]
            if (set(result)!={"status","ok","path","version","sha256","suite","log","exit_code"}
                or any(result[k]!=payload[k] for k in ("path","version","sha256","suite"))
                or type(result["ok"]) is not bool or not valid_text(result["log"],MAX_LOG*4)):
                raise ValueError("wrong result binding")
            status=result["status"]
            state=obs["state"]
            codes={"passed":0,"failed":1,"rejected":2}
            if state in ("pending","running") and status==state and not result["ok"] and result["exit_code"] is None:
                observation=Observation(obs["execution_id"],"running",canonical(result))
            elif state=="completed" and status in ("passed","failed","rejected","timed_out","executor_error"):
                if result["ok"]!=(status=="passed"):
                    raise ValueError("wrong success")
                if status in codes and (type(result["exit_code"]) is not int or result["exit_code"]!=codes[status]):
                    raise ValueError("wrong exit code")
                observation=Observation(obs["execution_id"],"completed",canonical(result))
            elif state=="canceled" and status=="canceled" and not result["ok"]:
                observation=Observation(obs["execution_id"],"canceled",canonical(result))
        except (ValueError,KeyError,TypeError,UnicodeError):
            observation=None
        # Unknown, missing or invalid receipts park rather than replay.
        HarnessStore.observe(self,lease,oid,observation)

    def abort_parked(self,rid,epoch,reason):
        with self.db.transaction():
            self.db.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE",(rid,))
            active=self.db.execute("""SELECT 1 FROM harness_operations o JOIN workspace_intents i USING(operation_id)
                WHERE o.run_id=%s AND i.tool_name=%s AND o.state IN ('dispatching','running','unknown') LIMIT 1""",
                (rid,self.test_tool)).fetchone()
            if active:
                raise ValueError("external outcome uncertain; operator abort requires confirmed external result")
            return super().abort_parked(rid,epoch,reason)

