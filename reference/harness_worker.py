"""Validate bounded tool batches, then resume one durable transition per claim."""
import json

from persistent_runtime import LostLease
from unified_store import DIGEST
from unified_worker import ChatModel, ProtocolError, ScriptedModel, validate
from harness_store import MAX_BATCH


def validate_batch(reason, message, history):
    if not isinstance(message, dict) or message.get("role") != "assistant":
        raise ProtocolError("invalid assistant message")
    if reason == "stop":
        return validate("final_model", reason, message)
    calls = message.get("tool_calls")
    if reason != "tool_calls" or not isinstance(calls, list) or not 1 <= len(calls) <= MAX_BATCH:
        raise ProtocolError("invalid tool batch")
    seen = {call["id"] for msg in history if msg["role"]=="assistant" for call in msg.get("tool_calls",[])}
    result = []
    for call in calls:
        single = validate("first_model", reason, {**message,"tool_calls":[call]})
        normalized = single["tool_calls"][0]
        if normalized["id"] in seen:
            raise ProtocolError("reused tool call ID")
        seen.add(normalized["id"])
        result.append(normalized)
    return {"role":"assistant","content":message.get("content"),"tool_calls":result}


class HarnessScriptedModel(ScriptedModel):
    def complete(self, phase, history, settle):
        settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
        rounds = sum(msg["role"] == "assistant" for msg in history)
        if rounds < 2:
            return "tool_calls", {"role":"assistant","content":None,"tool_calls":[
                {"id":f"probe-{rounds+1}-{n}","type":"function","function":{"name":"sandbox_probe","arguments":"{}"}}
                for n in range(2 if rounds==0 else 1)]}
        results = [msg["content"] for msg in history if msg["role"]=="tool"]
        return "stop", {"role":"assistant","content":"Probe results: "+", ".join(results)}


class HarnessChatModel(ChatModel):
    system_instruction = ("Use sandbox_probe with empty arguments as needed (up to four calls per response), "
                          "then summarize the actual tool results or answer directly. Use unique tool call IDs. "
                          "The provider is a simulated probe; do not claim real sandbox execution.")


def step(store, model, provider, worker, ttl=90, after_dispatch=lambda:None):
    if provider.identity != store.provider_identity:
        raise ValueError("provider identity mismatch")
    if store.profile.mode == "chat":
        if (not isinstance(model,HarnessChatModel) or model.url!=store.profile.base_url.rstrip("/")+"/chat/completions"
            or model.model!=store.profile.model):
            raise ValueError("model profile mismatch")
    elif not isinstance(model,HarnessScriptedModel):
        raise ValueError("expected harness scripted model")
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
            return True
        op = store.prepare(lease,state)
        if op is None:
            return True
        oid,digest,identity,opstate,_,_ = op
        if identity != provider.identity or digest != DIGEST:
            store.park(lease,"invalid_operation_binding",state)
            return True
        try:
            if state == "cancel_requested":
                obs = provider.cancel(oid,digest)
            elif opstate == "planned":
                obs = provider.start(oid,digest)
                after_dispatch()
            else:
                obs = provider.lookup(oid)
        except Exception:
            try:
                obs = provider.lookup(oid)
            except Exception:
                obs = None
        store.observe(lease,oid,obs)
    except LostLease:
        pass
    return True
