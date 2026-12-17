"""Unified command Profile: PG snapshots, resource placement, receipt/log/report commit."""
import base64
from contextlib import closing
from dataclasses import asdict,dataclass

from cluster_project import ClusterProfile,ClusterProjectStore,initialize_cluster
from command_contract import COMMANDS,MAX_TIMEOUT,manifest,validate_command
from command_observation import Receipt,normalize_receipt
from docker_backend import IMAGE
from harness_store import HarnessStore
from persistent_runtime import LostLease
from pg_store import open_db
from project_manifest import HEX,REPORT,manifest_entries
from project_store import ProjectContext,LOCAL_REGISTRY,remote_only
from remote_agent import Observation
from workspace_store import WorkspaceContext
from workspace_tools import ToolSpec,canonical,content_digest,digest

COMMAND_TOOL="workspace_run_command"
TEST_PATH="tests/test_calculator.py"
TEST_CONTENT="""import time, unittest
from src.calculator import add
from src.adjustment import add as adjust

class CalculatorTest(unittest.TestCase):
    def test_composed_cases(self):
        print("running composed tests", flush=True)
        time.sleep(1.6)
        for a,b,c,expected in [(2,3,4,9),(-4,1,2,-1),(0,0,0,0),(7,-9,-3,-5)]:
            with self.subTest(a=a,b=b,c=c):
                self.assertEqual(adjust(add(a,b),c),expected)
        print("composed tests finished", flush=True)
"""


def command_args(args):
    if (not isinstance(args,dict) or set(args)!={"expected_manifest_id","command","timeout"}
        or not isinstance(args["expected_manifest_id"],str) or not HEX.fullmatch(args["expected_manifest_id"])
        or args["command"] not in COMMANDS or type(args["timeout"]) is not int or not 1<=args["timeout"]<=MAX_TIMEOUT):
        raise ValueError("invalid command args")


COMMAND_REGISTRY={**LOCAL_REGISTRY,COMMAND_TOOL:ToolSpec(
    "Execute a permitted Python command on the exact manifest in a networkless isolated container. Call alone.",
    {"expected_manifest_id":{"type":"string","pattern":"^[a-f0-9]{64}$"},
     "command":{"type":"string","enum":list(COMMANDS)},"timeout":{"type":"integer","minimum":1,"maximum":MAX_TIMEOUT}},
    ("expected_manifest_id","command","timeout"),command_args,remote_only)}


@dataclass(frozen=True)
class CommandClusterProfile(ClusterProfile):
    contract:str="command-cluster-v1"
    image_id:str=""
    def __post_init__(self):
        cfg=asdict(self);cfg.pop("image_id");cfg["contract"]="cluster-managed-project-v1";ClusterProfile(**cfg)
        if self.contract!="command-cluster-v1" or not isinstance(self.image_id,str) or not IMAGE.fullmatch(self.image_id):raise ValueError("dedicated command cluster profile and image required")


def initialize_command_cluster(dsn,profile,bindings,schema="agent_command_cluster"):
    if not isinstance(profile,CommandClusterProfile) or schema=="agent_cluster":raise ValueError("separate command cluster profile")
    initialize_cluster(dsn,profile,bindings,schema)
    with closing(open_db(dsn,schema)) as db,db.transaction():
        db.execute("""CREATE TABLE IF NOT EXISTS command_receipts(
            operation_id text PRIMARY KEY REFERENCES harness_operations(operation_id),
            execution_id text NOT NULL,container_id text,provider_state text NOT NULL,
            log bytea NOT NULL CHECK(octet_length(log)<=8192),truncated boolean NOT NULL,exit_code integer,oom boolean NOT NULL)""")


class CommandClusterStore(ClusterProjectStore):
    test_tool=COMMAND_TOOL
    registry=COMMAND_REGISTRY
    validate_args=staticmethod(command_args)

    def __init__(self,dsn,profile,schema="agent_command_cluster"):
        if not isinstance(profile,CommandClusterProfile) or schema=="agent_cluster":raise ValueError("dedicated command cluster profile")
        super().__init__(dsn,profile,schema)
        try:self.db.execute("SELECT 1 FROM command_receipts LIMIT 1")
        except BaseException:self.close();raise

    def submit_task(self,key,goal,require_approval=False):
        with self.db.transaction():
            rid,created=super().submit_task(key,goal,require_approval)
            if created:
                self.db.execute("INSERT INTO workspace_revisions(run_id,path,version,sha256,content) VALUES(%s,%s,1,%s,%s)",(rid,TEST_PATH,content_digest(TEST_CONTENT),TEST_CONTENT))
            return rid,created

    def make_snapshot(self,lease,oid,args):
        current=ProjectContext(self.db,lease.run_id,oid).manifest()
        if current["manifest_id"]!=args["expected_manifest_id"]:
            return None,{"ok":False,"status":"manifest_conflict","current_manifest_id":current["manifest_id"]}
        try:payload=manifest(current["files"],args["command"],args["timeout"])
        except ValueError:return None,{"ok":False,"status":"invalid_command_snapshot"}
        return payload,None

    def validate_snapshot(self,payload,args):
        validate_command(payload)
        if (payload["manifest_id"],payload["command"],payload["timeout"])!=(args["expected_manifest_id"],args["command"],args["timeout"]):raise ValueError("command snapshot binding")

    def snapshot_projection(self,payload):
        return {"manifest_id":payload["manifest_id"],"command":payload["command"],"timeout":payload["timeout"],"files":manifest_entries(payload["files"])}

    def _task_projection(self,rid):
        task=super()._task_projection(rid)
        if task is None:return None
        rows=self.db.execute("""SELECT c.operation_id,c.execution_id,c.container_id,c.provider_state,c.log,c.truncated,c.exit_code,c.oom
            FROM command_receipts c JOIN harness_operations o USING(operation_id) WHERE o.run_id=%s""",(rid,)).fetchall()
        receipts={r[0]:{"execution_id":r[1],"container_id":r[2],"provider_state":r[3],
                        "log_b64":base64.b64encode(r[4]).decode(),"next_offset":len(r[4]),"log_truncated":r[5],"exit_code":r[6],"oom":r[7]} for r in rows}
        for op in task["operations"]:
            if op["operation_id"] in receipts:op["command_receipt"]=receipts[op["operation_id"]]
        return task

    def observe_execution(self,lease,oid,sha,payload,obs):
        with self.db.transaction():
            row=self.db.execute("SELECT state FROM runs WHERE id=%s FOR UPDATE",(lease.run_id,)).fetchone()
            if not row or row[0] not in ("running","cancel_requested"):raise LostLease(lease)
            state=row[0];self._owned(lease,state)
            op=self.db.execute("""SELECT o.execution_id,o.state,e.digest,e.payload FROM harness_operations o
                JOIN execution_inputs e USING(operation_id) WHERE o.operation_id=%s AND o.run_id=%s""",(oid,lease.run_id)).fetchone()
            prev=self.db.execute("SELECT execution_id,container_id,provider_state,log,truncated,exit_code,oom FROM command_receipts WHERE operation_id=%s",(oid,)).fetchone()
            try:
                if not op or op[1] not in ("dispatching","running") or op[2:]!=(sha,payload):raise ValueError("snapshot mismatch")
                previous=Receipt(*prev) if prev else None
                receipt=normalize_receipt(oid,sha,payload,obs,previous)
                if op[0] and op[0]!=receipt.execution_id:raise ValueError("execution identity conflict")
            except (ValueError,TypeError,KeyError,UnicodeError):
                HarnessStore.observe(self,lease,oid,None);return
            # The normalized receipt, output prefix, artifact import and
            # checkpoint/event are committed in the same PostgreSQL transaction.
            self.db.execute("""INSERT INTO command_receipts VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(operation_id) DO UPDATE SET container_id=excluded.container_id,
                provider_state=excluded.provider_state,log=excluded.log,truncated=excluded.truncated,
                exit_code=excluded.exit_code,oom=excluded.oom""",
                (oid,receipt.execution_id,receipt.container_id,receipt.state,receipt.log,receipt.truncated,receipt.exit_code,receipt.oom))
            result=receipt.summary(payload)
            if receipt.state in ("completed","timed_out"):
                current=ProjectContext(self.db,lease.run_id,oid).manifest()
                if state=="cancel_requested":imported={"ok":False,"error":"run_canceled"}
                elif current["manifest_id"]!=payload["manifest_id"]:imported={"ok":False,"error":"manifest_conflict"}
                else:
                    old=next((f for f in payload["files"] if f["path"]==REPORT),None)
                    imported=WorkspaceContext(self.db,lease.run_id,oid).write(REPORT,old["version"] if old else 0,receipt.report(payload))
                result["artifact_import"]=imported
                observed="completed"
            elif receipt.state=="canceled":observed="canceled"
            else:observed="running"
            HarnessStore.observe(self,lease,oid,Observation(receipt.execution_id,observed,canonical(result)))
