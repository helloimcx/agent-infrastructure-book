"""Small non-streaming Chat Completions adapter for the teaching Harness."""
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from minimal_harness import Call, Reply, HarnessError

MAX_RESPONSE = 1024 * 1024
TOOLS = [{"type":"function","function":{"name":"analyze",
    "description":"Count words in the exact user input",
    "parameters":{"type":"object","properties":{"text":{"type":"string"}},
                  "required":["text"],"additionalProperties":False}}}]

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class ChatAdapter:
    def __init__(self, base_url, api_key, model, timeout=20):
        u = urlsplit(base_url)
        if (u.scheme != "https" and not (u.scheme=="http" and u.hostname in ("127.0.0.1","localhost","::1"))) or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError("use HTTPS or explicit loopback HTTP base URL")
        if not api_key or not model or not 0 < timeout <= 30:
            raise ValueError("model, key and bounded timeout required")
        self.url = base_url.rstrip("/")+"/chat/completions"
        self.key = api_key
        self.model = model
        self.timeout = timeout
        self.opener = build_opener(NoRedirect())

    @classmethod
    def from_env(cls):
        return cls(os.environ["AGENT_MODEL_BASE_URL"],os.environ["AGENT_MODEL_API_KEY"],
                   os.environ["AGENT_MODEL_NAME"])

    def messages(self, history):
        out=[{"role":"system","content":"You may count words in the exact user input using analyze. Do not request other tools."}]
        for m in history:
            if m["role"]=="user":
                out.append({"role":"user","content":m["text"]})
            elif m["role"]=="assistant":
                reply=m["reply"]
                msg={"role":"assistant","content":reply.text or None}
                if reply.calls:
                    msg["tool_calls"]=[{"id":c.call_id,"type":"function","function":{
                        "name":c.name,"arguments":json.dumps(c.arguments)}} for c in reply.calls]
                out.append(msg)
            elif m["role"]=="tool":
                if not m["call_id"]:
                    raise HarnessError("missing tool call id")
                out.append({"role":"tool","tool_call_id":m["call_id"],"content":str(m["result"])})
            else:
                raise HarnessError("unsupported role")
        return out

    def __call__(self, history, on_usage=None):
        payload={"model":self.model,"messages":self.messages(history),"tools":TOOLS,
                 "stream":False,"max_tokens":512}
        req=Request(self.url,data=json.dumps(payload).encode(),headers={
            "Authorization":"Bearer "+self.key,"Content-Type":"application/json"})
        try:
            with self.opener.open(req,timeout=self.timeout) as response:
                raw=response.read(MAX_RESPONSE+1)
            if len(raw)>MAX_RESPONSE:
                raise ValueError("response too large")
            data=json.loads(raw)
            # Accounting is independent of whether the model response is usable.
            if on_usage is not None:
                on_usage(data.get("id"),data.get("usage"))
            choices=data["choices"]
            if len(choices)!=1:
                raise ValueError("expected one choice")
            choice=choices[0]
            reason=choice["finish_reason"]
            m=choice["message"]
            if reason not in ("stop","tool_calls") or m.get("role")!="assistant":
                raise ValueError("incomplete or unsupported response")
            content=m.get("content")
            if content is not None and not isinstance(content,str):
                raise ValueError("unsupported content")
            calls=[]
            seen=set()
            for c in m.get("tool_calls") or []:
                if c["type"]!="function" or not isinstance(c["id"],str) or not c["id"] or c["id"] in seen:
                    raise ValueError("invalid call identity")
                seen.add(c["id"])
                f=c["function"]
                args=json.loads(f["arguments"])
                if not isinstance(args,dict) or f["name"]!="analyze":
                    raise ValueError("invalid tool")
                calls.append(Call(f["name"],args,c["id"]))
            if bool(calls)!=(reason=="tool_calls"):
                raise ValueError("inconsistent finish reason")
            if len(calls)>8:
                raise ValueError("too many calls")
            return Reply(content or "",tuple(calls))
        except Exception:
            # Never expose provider response, URL credentials or request secrets.
            raise HarnessError("model request failed or unsupported response") from None
