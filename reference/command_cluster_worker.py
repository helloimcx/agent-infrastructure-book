"""Deterministic repair agent exercising a real command Profile, not a live model."""
import json
from execution_worker import ExecutionScriptedModel,step as execution_step
from workspace_worker import _batch,_call,_answer
from workspace_store import SEED_CONTENT,FIXED_CONTENT
from project_manifest import SOURCE_A
from project_store import MANIFEST_TOOL
from command_cluster_project import COMMAND_TOOL,TEST_PATH


class CommandScriptedModel(ExecutionScriptedModel):
    def complete(self,phase,history,settle):
        settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
        rounds=sum(m["role"]=="assistant" for m in history)
        results=[json.loads(m["content"]) for m in history if m["role"]=="tool"]
        def command(mid,call_id):
            return _batch(_call(call_id,COMMAND_TOOL,expected_manifest_id=mid,command="python-unittest",timeout=15))
        if rounds==0:return _batch(_call("manifest",MANIFEST_TOOL),_call("read-a","workspace_read",path=SOURCE_A),_call("read-tests","workspace_read",path=TEST_PATH))
        if rounds==1 and results[-2].get("content")==SEED_CONTENT:return command(results[-3]["manifest_id"],"test-before")
        if rounds==2 and results[-1].get("status")=="failed" and results[-1].get("artifact_import",{}).get("ok"):
            return _batch(_call("fix","workspace_write",path=SOURCE_A,expected_version=1,content=FIXED_CONTENT))
        if rounds==3 and results[-1].get("ok"):return _batch(_call("manifest-after",MANIFEST_TOOL))
        if rounds==4 and results[-1].get("ok"):return command(results[-1]["manifest_id"],"test-after")
        if rounds==5 and results[-1].get("status")=="passed" and results[-1].get("artifact_import",{}).get("ok"):
            return _answer("Docker command repair verified: version 2 passed project tests; report imported.")
        return _answer("Could not verify Docker command repair; inspect recorded tool results.")


def validate_model(store,model):
    if not isinstance(model,CommandScriptedModel):raise ValueError("command scripted model required")


def step(store,model,provider,worker,ttl=90,after_submit=lambda:None):
    return execution_step(store,model,provider,worker,ttl,after_submit,model_validator=validate_model)
