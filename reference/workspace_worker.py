"""Bounded Workspace Harness: read, versioned write, syntax-check, summarize."""
import json

from persistent_runtime import LostLease
from unified_worker import ChatModel, ScriptedModel, ProtocolError, validate
from workspace_tools import MAX_BATCH, normalize_call, valid_text, tool_definitions, canonical, REGISTRY
from workspace_store import SEED_PATH, SEED_CONTENT, FIXED_CONTENT


def validate_batch(reason, message, history, registry=REGISTRY):
    if not isinstance(message,dict) or message.get("role")!="assistant":
        raise ProtocolError("invalid assistant message")
    content = message.get("content")
    if content is not None and not valid_text(content,8192):
        raise ProtocolError("invalid message content")
    if reason=="stop":
        return validate("final_model",reason,message)
    calls = message.get("tool_calls")
    if reason!="tool_calls" or not isinstance(calls,list) or not 1<=len(calls)<=MAX_BATCH:
        raise ProtocolError("invalid workspace batch")
    seen = {c["id"] for msg in history if msg["role"]=="assistant" for c in msg.get("tool_calls",[])}
    result = []
    for call in calls:
        normalized = normalize_call(call,registry)
        if normalized["id"] in seen:
            raise ProtocolError("duplicate or reused call ID")
        seen.add(normalized["id"])
        result.append(normalized)
    return {"role":"assistant","content":content,"tool_calls":result}


def _call(cid,name,**args):
    return {"id":cid,"type":"function","function":{"name":name,"arguments":canonical(args)}}


def _batch(*calls):
    return "tool_calls",{"role":"assistant","content":None,"tool_calls":list(calls)}


def _answer(content):
    return "stop",{"role":"assistant","content":content}


class WorkspaceScriptedModel(ScriptedModel):
    def complete(self,phase,history,settle):
        settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
        rounds = sum(msg["role"]=="assistant" for msg in history)
        results = [json.loads(msg["content"]) for msg in history if msg["role"]=="tool"]
        if rounds==0:
            return _batch(_call("read-seed","workspace_read",path=SEED_PATH))
        if rounds==1 and results[-1].get("ok") and results[-1].get("content")==SEED_CONTENT:
            return _batch(_call("write-fix","workspace_write",path=SEED_PATH,expected_version=results[-1]["version"],content=FIXED_CONTENT))
        if rounds==2 and results[-1].get("ok"):
            return _batch(_call("check-fix","workspace_check_python",path=SEED_PATH,expected_version=results[-1]["version"]),
                          _call("read-fix","workspace_read",path=SEED_PATH))
        if (rounds==3 and results[-2].get("ok") and results[-1].get("ok")
            and results[-1].get("content")==FIXED_CONTENT and results[-2]["sha256"]==results[-1]["sha256"]):
            return _answer("Demo repair saved as version 2; Python syntax check passed. No code was executed.")
        return _answer("Demo could not verify the expected edit; inspect the recorded tool results.")


class WorkspaceChatModel(ChatModel):
    tools = tool_definitions()
    system_instruction = ("You have a bounded Run-scoped text workspace seeded with src/calculator.py. "
        "Read before writing; use current expected_version and unique tool call IDs. "
        "Inspect actual tool results including errors. Python check parses syntax only; "
        "never claim tests ran. No shell, network, host filesystem or external tools.")


def step(store,model,provider,worker,ttl=90,after_effect=lambda:None):
    if provider is not None:
        raise ValueError("workspace has no external provider")
    if store.profile.mode=="chat":
        if (not isinstance(model,WorkspaceChatModel) or model.url!=store.profile.base_url.rstrip("/")+"/chat/completions"
            or model.model!=store.profile.model):
            raise ValueError("model profile mismatch")
    elif not isinstance(model,WorkspaceScriptedModel):
        raise ValueError("expected workspace scripted model")
    lease = store.claim(worker,ttl)
    if lease is None:
        return False
    try:
        state,phase,history = store.checkpoint(lease)
        if state=="running" and phase in ("first_model","final_model"):
            req = store.reserve(lease)
            if req is None:
                return True
            try:
                reason,msg = model.complete(phase,history,lambda rid,usage:store.settle(req,rid,usage))
                message = validate_batch(reason,msg,history)
            except Exception:
                store.settle(req,None,None)
                store.park(lease,"model_response_unusable")
                return True
            store.settle(req,None,None)
            store.model_committed(lease,req,phase,history,message)
        else:
            store.execute_local(lease,state,after_effect)
    except LostLease:
        pass
    return True
