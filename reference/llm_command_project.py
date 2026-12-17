"""Separate immutable LLM command profile and receipt-gated project deliveries."""
import json
from contextlib import closing
from dataclasses import asdict,dataclass,fields
from psycopg.types.json import Jsonb
from agent_server import Conflict,MAX_GOAL
from command_cluster_project import CommandClusterProfile,CommandClusterStore,initialize_command_cluster,COMMAND_TOOL
from command_observation import Receipt
from harness_store import HarnessStore
from llm_project_contract import import_project,tests_digest,editable_path,build_delivery
from llm_command_model import validate_endpoint
from pg_store import open_db
from project_store import ProjectContext
from unified_store import Profile
from workspace_tools import digest,valid_text


@dataclass(frozen=True)
class LLMCommandProfile(CommandClusterProfile):
    mode:str="chat"
    credential_ref:str="env:AGENT_MODEL_API_KEY"
    max_calls:int=12
    token_threshold:int=20000
    contract:str="llm-command-cluster-v1"
    max_completion_tokens:int=1024
    max_context_bytes:int=131072

    def __post_init__(self):
        cfg=asdict(self);cfg.pop("max_completion_tokens");cfg.pop("max_context_bytes")
        CommandClusterProfile(**dict(cfg,contract="command-cluster-v1",mode="scripted",base_url="",model="scripted-v1",credential_ref="none"))
        if (self.contract!="llm-command-cluster-v1" or self.mode!="chat" or self.credential_ref!="env:AGENT_MODEL_API_KEY"
            or self.model=="scripted-v1" or not self.model or not valid_text(self.model,128)
            or type(self.max_completion_tokens) is not int or not 64<=self.max_completion_tokens<=2048
            or type(self.max_context_bytes) is not int or not 4096<=self.max_context_bytes<=262144):
            raise ValueError("invalid LLM profile")
        validate_endpoint(self.base_url)
        Profile(**dict({f.name:getattr(self,f.name) for f in fields(Profile)},contract="fixed-probe-v1"))


def initialize_llm_cluster(dsn,profile,bindings,schema="agent_llm_command_cluster"):
    if not isinstance(profile,LLMCommandProfile) or schema=="agent_command_cluster":raise ValueError("dedicated LLM schema and profile")
    initialize_command_cluster(dsn,profile,bindings,schema)
    with closing(open_db(dsn,schema)) as db,db.transaction():
        db.execute("""CREATE TABLE IF NOT EXISTS project_imports(
            run_id text PRIMARY KEY REFERENCES runs(id), import_digest text NOT NULL,
            manifest_id text NOT NULL, tests_digest text NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS verified_deliveries(
            run_id text PRIMARY KEY REFERENCES runs(id), bundle_digest text NOT NULL, bundle jsonb NOT NULL)""")


class LLMProjectContext(ProjectContext):
    def write(self,path,expected,content):
        if not editable_path(path):return {"ok":False,"error":"read_only_project_path","path":path}
        return super().write(path,expected,content)


class LLMCommandStore(CommandClusterStore):
    context_type=LLMProjectContext

    def __init__(self,dsn,profile,schema="agent_llm_command_cluster"):
        if not isinstance(profile,LLMCommandProfile) or schema=="agent_command_cluster":raise ValueError("dedicated LLM schema and profile")
        super().__init__(dsn,profile,schema)
        try:
            self.db.execute("SELECT 1 FROM project_imports LIMIT 1")
            self.db.execute("SELECT 1 FROM verified_deliveries LIMIT 1")
        except BaseException:self.close();raise

    def submit_task(self,key,goal,require_approval=False):
        raise ValueError("explicit project import required")

    def submit_project(self,key,goal,require_approval,project):
        if not valid_text(goal,MAX_GOAL) or not goal.strip():raise ValueError("invalid goal")
        p=import_project(project);sha=digest(p)
        with self.db.transaction():
            rid,created=HarnessStore.submit_task(self,key,goal,require_approval)
            if created:
                self.db.execute("INSERT INTO project_imports VALUES(%s,%s,%s,%s)",(rid,sha,p["manifest_id"],tests_digest(p["files"])))
                for f in p["files"]:
                    self.db.execute("INSERT INTO workspace_revisions(run_id,path,version,sha256,content) VALUES(%s,%s,%s,%s,%s)",
                                    (rid,f["path"],f["version"],f["sha256"],f["content"]))
            elif self.db.execute("SELECT import_digest FROM project_imports WHERE run_id=%s",(rid,)).fetchone()!=(sha,):
                raise Conflict("idempotency key reused with different project")
            return rid,created

    def finish_model_answer(self,lease,message):
        # Called in the same fenced transaction as checkpoint/usage commit.
        rid=lease.run_id
        row=self.db.execute("""SELECT o.operation_id,o.state,o.execution_id,o.output,e.digest,e.payload,
            c.execution_id,c.container_id,c.provider_state,c.log,c.truncated,c.exit_code,c.oom
            FROM harness_operations o JOIN workspace_intents i USING(operation_id)
            LEFT JOIN execution_inputs e USING(operation_id) LEFT JOIN command_receipts c USING(operation_id)
            WHERE o.run_id=%s AND i.tool_name=%s ORDER BY o.round_no DESC,o.position DESC LIMIT 1""",(rid,COMMAND_TOOL)).fetchone()
        imported=self.db.execute("SELECT manifest_id,tests_digest FROM project_imports WHERE run_id=%s",(rid,)).fetchone()
        try:
            if not row or row[1]!="completed" or not row[2] or row[2]!=row[6] or digest(row[5])!=row[4] or not imported:
                raise ValueError("missing command evidence")
            bundle=build_delivery(ProjectContext(self.db,rid,None).manifest()["files"],row[5],Receipt(*row[6:]),
                                  row[0],json.loads(row[3]),*imported)
        except (ValueError,TypeError,KeyError,AttributeError):
            self._event(rid,"delivery_unverified",lease.epoch)
            self._finish(rid,lease.epoch,"failed","No verified delivery: passing unittest required on current project.")
            return
        self.db.execute("INSERT INTO verified_deliveries VALUES(%s,%s,%s)",(rid,digest(bundle),Jsonb(bundle)))
        self._event(rid,"delivery_verified",lease.epoch)
        self._finish(rid,lease.epoch,"succeeded","Verified delivery: current project passed imported unittest.")

    def _task_projection(self,rid):
        task=super()._task_projection(rid)
        if task is None:return None
        row=self.db.execute("SELECT import_digest,manifest_id,tests_digest FROM project_imports WHERE run_id=%s",(rid,)).fetchone()
        task["project_import"]=dict(zip(("import_digest","manifest_id","tests_digest"),row))
        delivery=self.db.execute("SELECT bundle_digest,bundle FROM verified_deliveries WHERE run_id=%s",(rid,)).fetchone()
        task["delivery"]={"status":"verified","digest":delivery[0],"bundle":delivery[1]} if delivery else {"status":"not_verified"}
        return task


def submit_project(store,key,goal,gated,data):
    if set(data) not in ({"goal","project"},{"goal","project","require_approval"}):raise ValueError("invalid submission")
    return store.submit_project(key,goal,gated,data["project"])
