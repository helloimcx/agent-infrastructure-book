"""Resumable fixed-probe model loop with a durable checkpoint per turn."""
import json
from urllib.request import Request

from model_adapter import ChatAdapter, MAX_RESPONSE
from persistent_runtime import LostLease
from unified_store import DIGEST

TOOLS=[{"type":"function","function":{"name":"sandbox_probe",
    "description":"Read the operating environment using a fixed probe, no arbitrary commands.",
    "parameters":{"type":"object","properties":{},"additionalProperties":False}}}]

class ProtocolError(RuntimeError): pass

def validate(phase,reason,message):
    if not isinstance(message,dict) or message.get("role")!="assistant":
        raise ProtocolError("invalid assistant message")
    content=message.get("content")
    if content is not None and (not isinstance(content,str) or len(content)>8192 or "\x00" in content):
        raise ProtocolError("invalid content")
    calls=message.get("tool_calls")
    if phase=="first_model":
        if reason!="tool_calls" or not isinstance(calls,list) or len(calls)!=1:
            raise ProtocolError("expected exactly one fixed probe")
        call=calls[0]
        try:
            cid=call["id"]
            fn=call["function"]
            if (not isinstance(cid,str) or not 0<len(cid)<=256 or "\x00" in cid
                or call["type"]!="function" or fn["name"]!="sandbox_probe"
                or json.loads(fn["arguments"])!={}):
                raise ValueError()
        except (ValueError,KeyError,TypeError):
            raise ProtocolError("invalid probe request") from None
        return {"role":"assistant","content":content,"tool_calls":[{"id":cid,"type":"function",
                "function":{"name":"sandbox_probe","arguments":"{}"}}]}
    if phase!="final_model" or reason!="stop" or calls or not isinstance(content,str) or not content:
        raise ProtocolError("expected final text answer")
    return {"role":"assistant","content":content}

class ScriptedModel:
    def complete(self,phase,history,settle):
        # Synthetic zero usage, not a provider bill or an actual token count.
        settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
        if phase=="first_model":
            return "tool_calls",{"role":"assistant","content":None,"tool_calls":[{"id":"probe-1","type":"function","function":{"name":"sandbox_probe","arguments":"{}"}}]}
        return "stop",{"role":"assistant","content":"Probe result: "+history[-1]["content"]}

class ChatModel(ChatAdapter):
    tools = TOOLS
    system_instruction = "First call sandbox_probe exactly once with empty arguments, then summarize its actual result. Do not claim other actions."

    def complete(self,phase,history,settle):
        payload={"model":self.model,"messages":[{"role":"system","content":
          self.system_instruction}]+history,
          "tools":self.tools,"stream":False,"max_tokens":512}
        req=Request(self.url,data=json.dumps(payload).encode(),headers={
            "Authorization":"Bearer "+self.key,"Content-Type":"application/json"})
        try:
            with self.opener.open(req,timeout=self.timeout) as response:
                raw=response.read(MAX_RESPONSE+1)
            if len(raw)>MAX_RESPONSE: raise ProtocolError("response too large")
            data=json.loads(raw)
            settle(data.get("id"),data.get("usage"))
            if len(data["choices"])!=1: raise ProtocolError("expected one choice")
            choice=data["choices"][0]
            return choice["finish_reason"],choice["message"]
        except Exception:
            raise ProtocolError("model request or response failed") from None

def step(store,model,provider,worker,ttl=90,after_dispatch=lambda:None):
    if provider.identity!=store.provider_identity:
        raise ValueError("provider identity mismatch")
    if store.profile.mode=="chat":
        if not isinstance(model,ChatModel) or model.url!=store.profile.base_url.rstrip("/")+"/chat/completions" or model.model!=store.profile.model:
            raise ValueError("model profile mismatch")
    elif not isinstance(model,ScriptedModel):
        raise ValueError("expected scripted model")
    lease=store.claim(worker,ttl)
    if lease is None: return False
    try:
        state,phase,history=store.checkpoint(lease)
        if state=="cancel_requested":
            op=store.prepare(lease,state)
            if not op or op[3] in ("planned","completed","canceled"):
                store.finish_cancel(lease)
                return True
        elif phase in ("first_model","final_model"):
            req=store.reserve(lease)
            if req is None: return True
            try:
                reason,msg=model.complete(phase,history,lambda rid,usage:store.settle(req,rid,usage))
                message=validate(phase,reason,msg)
            except Exception:
                store.settle(req,None,None)
                store.park(lease,"model_response_unusable")
                return True
            store.settle(req,None,None)
            store.model_committed(lease,req,phase,history,message)
            return True
        else:
            op=store.prepare(lease,state)
        if not op or op[2]!=provider.identity or op[1]!=DIGEST:
            store.park(lease,"invalid_operation_binding",state)
            return True
        oid,digest,_,opstate,_,_=op
        try:
            if state=="cancel_requested":
                obs=provider.cancel(oid,digest)
            elif opstate=="planned":
                obs=provider.start(oid,digest)
                after_dispatch()
            else:
                obs=provider.lookup(oid)
        except Exception:
            try: obs=provider.lookup(oid)
            except Exception: obs=None
        store.observe(lease,obs)
    except LostLease:
        # The next valid owner handles cancellation/recovery. Never write stale state.
        pass
    return True

