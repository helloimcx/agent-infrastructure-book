"""Scripted multi-file repair or explicit Chat Completions adapter."""
import json
from execution_worker import ExecutionScriptedModel, step as execution_step
from workspace_worker import WorkspaceChatModel, _batch, _call, _answer
from workspace_store import SEED_CONTENT, FIXED_CONTENT
from workspace_tools import tool_definitions
from project_store import PROJECT_REGISTRY, TEST_TOOL, MANIFEST_TOOL, ADJUSTMENT_CONTENT
from project_manifest import SOURCE_A,SOURCE_B


class ProjectScriptedModel(ExecutionScriptedModel):
    def complete(self,phase,history,settle):
        settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
        rounds=sum(m["role"]=="assistant" for m in history)
        results=[json.loads(m["content"]) for m in history if m["role"]=="tool"]
        if rounds==0:
            return _batch(_call("manifest-before",MANIFEST_TOOL),
                          _call("read-a","workspace_read",path=SOURCE_A),
                          _call("read-b","workspace_read",path=SOURCE_B))
        if rounds==1 and results[-2].get("content")==SEED_CONTENT and results[-1].get("content")==ADJUSTMENT_CONTENT:
            return _batch(_call("test-before",TEST_TOOL,expected_manifest_id=results[-3]["manifest_id"]))
        if rounds==2 and results[-1].get("status")=="failed" and results[-1].get("artifact_import",{}).get("ok"):
            return _batch(_call("fix","workspace_write",path=SOURCE_A,expected_version=1,content=FIXED_CONTENT))
        if rounds==3 and results[-1].get("ok"):
            return _batch(_call("manifest-after",MANIFEST_TOOL))
        if rounds==4 and results[-1].get("ok"):
            return _batch(_call("test-after",TEST_TOOL,expected_manifest_id=results[-1]["manifest_id"]))
        if rounds==5 and results[-1].get("status")=="passed" and results[-1].get("artifact_import",{}).get("ok"):
            return _answer("Multi-file repair verified: version 2 passed all four composed tests; report imported into Workspace.")
        return _answer("Could not verify multi-file repair; inspect recorded tool results.")


class ProjectChatModel(WorkspaceChatModel):
    tools=tool_definitions(PROJECT_REGISTRY)
    system_instruction=("You have a Run-scoped bounded text workspace. Inspect manifest and files before editing. "
        "The only execution tool is a fixed two-module arithmetic suite, which requires exact current manifest ID "
        "and must be called alone. Write source via expected_version. Reports are provider-owned. "
        "Do not claim arbitrary Python execution or tests not confirmed by the tool.")


def validate_model(store,model):
    if store.profile.mode=="chat":
        if not isinstance(model,ProjectChatModel) or model.url!=store.profile.base_url.rstrip("/")+"/chat/completions" or model.model!=store.profile.model:
            raise ValueError("model profile mismatch")
    elif not isinstance(model,ProjectScriptedModel):
        raise ValueError("project scripted model required")


def step(store,model,provider,worker,ttl=90,after_submit=lambda:None):
    return execution_step(store,model,provider,worker,ttl,after_submit,model_validator=validate_model)
