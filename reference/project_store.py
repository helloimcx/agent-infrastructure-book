"""Manifest-bound execution and transactional, allow-listed report import."""
import re
from contextlib import closing
from dataclasses import asdict, dataclass

from execution_store import ExecutionProfile, ExecutionStore, initialize_execution
from harness_store import HarnessStore
from persistent_runtime import LostLease
from remote_agent import Observation
from unified_store import Profile
from workspace_store import WorkspaceContext, SEED_CONTENT
from workspace_tools import (REGISTRY, ToolSpec, canonical, content_digest, digest, valid_text)
from project_manifest import (HEX, REPORT, SOURCE_A, SOURCE_B, SUITE, make_manifest,
                              manifest_entries, validate_manifest, validate_result)

TEST_TOOL="workspace_test_project"
MANIFEST_TOOL="workspace_manifest"
PROVIDER_REF=re.compile(r"(?:project:[a-f0-9]{32}|e2b-project:[A-Za-z0-9_-]{1,128}:[a-f0-9]{32})")
ADJUSTMENT_CONTENT="def add(a, b):\n    return a + b\n"


def no_args(args):
    if not isinstance(args,dict) or args:
        raise ValueError("empty arguments required")


def test_args(args):
    if (not isinstance(args,dict) or set(args)!={"expected_manifest_id"}
        or not isinstance(args["expected_manifest_id"],str) or not HEX.fullmatch(args["expected_manifest_id"])):
        raise ValueError("expected manifest ID required")


def manifest_tool(context,args):
    payload=context.manifest()
    return {"ok":True,"manifest_id":payload["manifest_id"],"files":manifest_entries(payload["files"])}


def remote_only(*_):
    raise RuntimeError("project tests require external executor")


LOCAL_REGISTRY={**REGISTRY,MANIFEST_TOOL:ToolSpec("Read current immutable manifest ID and file metadata.",{},(),no_args,manifest_tool)}
PROJECT_REGISTRY={**LOCAL_REGISTRY,TEST_TOOL:ToolSpec(
    "Execute the fixed two-module arithmetic suite against the exact current manifest and import its report.",
    {"expected_manifest_id":{"type":"string","pattern":"^[a-f0-9]{64}$"}},("expected_manifest_id",),test_args,remote_only)}


@dataclass(frozen=True)
class ProjectProfile(ExecutionProfile):
    max_calls: int=10
    contract: str="project-manifest-v1"

    def __post_init__(self):
        config=asdict(self)
        config["contract"]="fixed-probe-v1"
        Profile(**config)
        if self.contract!="project-manifest-v1" or self.provider_mode!="fixture" or not PROVIDER_REF.fullmatch(self.provider_ref):
            raise ValueError("dedicated project profile and provider identity required")


def check_profile(profile,schema):
    if not isinstance(profile,ProjectProfile) or schema in ("agent_demo","agent_unified","agent_harness","agent_workspace","agent_execution","public"):
        raise ValueError("dedicated project schema/profile required")


def initialize_project(dsn,profile,schema="agent_project"):
    check_profile(profile,schema)
    initialize_execution(dsn,profile,schema)


class ProjectContext(WorkspaceContext):
    def manifest(self):
        rows=self.db.execute("""SELECT DISTINCT ON (path) path,version,sha256,content FROM workspace_revisions
            WHERE run_id=%s ORDER BY path,version DESC""",(self.run_id,)).fetchall()
        files=[dict(zip(("path","version","sha256","content"),row)) for row in rows]
        # PostgreSQL collation can differ from Python's canonical byte/order.
        return make_manifest(sorted(files,key=lambda file:file["path"]))

    def write(self,path,expected,content):
        def overlaps(a,b):
            return a==b or a.startswith(b+"/") or b.startswith(a+"/")
        if overlaps(path,REPORT):
            return {"ok":False,"error":"reserved_artifact_path","path":path}
        paths=[f["path"] for f in self.manifest()["files"]]
        if any(other!=path and overlaps(path,other) for other in paths):
            return {"ok":False,"error":"path_collision","path":path}
        # Reserve one entry for the report even if it has not been emitted yet.
        if REPORT not in paths and path not in paths and len(paths)>=15:
            return {"ok":False,"error":"report_slot_reserved","path":path}
        return super().write(path,expected,content)


class ProjectStore(ExecutionStore):
    test_tool=TEST_TOOL
    registry=PROJECT_REGISTRY
    local_registry=LOCAL_REGISTRY
    context_type=ProjectContext
    validate_args=staticmethod(test_args)

    def __init__(self,dsn,profile,schema="agent_project"):
        check_profile(profile,schema)
        super().__init__(dsn,profile,schema)

    def provider_binding(self,provider):
        identity=provider.identity
        return "project:"+identity if re.fullmatch(r"[a-f0-9]{32}",identity) else identity

    def submit_task(self,key,goal,require_approval=False):
        with self.db.transaction():
            rid,created=super().submit_task(key,goal,require_approval)
            if created:
                self.db.execute("""INSERT INTO workspace_revisions(run_id,path,version,sha256,content)
                    VALUES(%s,%s,1,%s,%s)""",(rid,SOURCE_B,content_digest(ADJUSTMENT_CONTENT),ADJUSTMENT_CONTENT))
            return rid,created

    def _task_projection(self,rid):
        task=super()._task_projection(rid)
        if task is not None:
            payload=ProjectContext(self.db,rid,None).manifest()
            task["workspace"]["manifest_id"]=payload["manifest_id"]
        return task

    def snapshot_projection(self,payload):
        return {"manifest_id":payload["manifest_id"],"suite":payload["suite"],"files":manifest_entries(payload["files"])}

    def make_snapshot(self,lease,oid,args):
        payload=ProjectContext(self.db,lease.run_id,oid).manifest()
        if payload["manifest_id"]!=args["expected_manifest_id"]:
            return None,{"ok":False,"status":"manifest_conflict","current_manifest_id":payload["manifest_id"]}
        validate_manifest(payload)
        return payload,None

    def validate_snapshot(self,payload,args):
        validate_manifest(payload)
        if payload["manifest_id"]!=args["expected_manifest_id"]:
            raise ValueError("manifest mismatch")

    def observe_execution(self,lease,oid,sha,payload,obs):
        # Artifact and confirmed remote result/checkpoint commit atomically in
        # PostgreSQL. A replay after a rollback looks up the same provider ID.
        with self.db.transaction():
            row=self.db.execute("SELECT state FROM runs WHERE id=%s FOR UPDATE",(lease.run_id,)).fetchone()
            if not row or row[0] not in ("running","cancel_requested"):
                raise LostLease(lease)
            state=row[0]
            self._owned(lease,state)
            op=self.db.execute("""SELECT o.execution_id,o.state,e.digest,e.payload
                FROM harness_operations o JOIN execution_inputs e USING(operation_id)
                WHERE o.operation_id=%s AND o.run_id=%s""",(oid,lease.run_id)).fetchone()
            observation=None
            try:
                if (not op or op[1] not in ("dispatching","running") or op[2:]!=(sha,payload)
                    or digest(payload)!=sha or not isinstance(obs,dict) or obs["operation_id"]!=oid or obs["digest"]!=sha):
                    raise ValueError("invalid receipt binding")
                eid=obs["execution_id"]
                if not eid or not valid_text(eid,256) or (op[0] and eid!=op[0]):
                    raise ValueError("execution identity conflict")
                result=validate_result(payload,obs["result"]).copy()
                status=result["status"]
                remote=obs["state"]
                if remote in ("pending","running") and status==remote:
                    observation=Observation(eid,"running",canonical(result))
                elif remote=="canceled" and status=="canceled":
                    observation=Observation(eid,"canceled",canonical(result))
                elif remote=="completed" and status in ("passed","failed","rejected","timed_out","executor_error"):
                    observation=Observation(eid,"completed",canonical(result))
            except (ValueError,KeyError,TypeError,UnicodeError):
                observation=None
            # Never catch a post-write exception as an invalid receipt: the
            # whole PostgreSQL transaction must roll back in that case.
            if observation is not None and observation.state=="completed" and result["artifact"] is not None:
                artifact=result["artifact"]
                current=ProjectContext(self.db,lease.run_id,oid).manifest()
                if state=="cancel_requested":
                    imported={"ok":False,"error":"run_canceled"}
                elif current["manifest_id"]!=payload["manifest_id"]:
                    imported={"ok":False,"error":"manifest_conflict"}
                else:
                    old=next((f for f in payload["files"] if f["path"]==REPORT),None)
                    imported=WorkspaceContext(self.db,lease.run_id,oid).write(
                        REPORT,old["version"] if old else 0,artifact["content"])
                result["artifact_import"]=imported
                output=canonical(result)
                if len(output)>8192:
                    raise ValueError("artifact observation too large")
                observation=Observation(eid,"completed",output)
            HarnessStore.observe(self,lease,oid,observation)
