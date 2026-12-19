"""Workload client: never accepts an upstream secret or arbitrary request target."""
import json
import re
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,ProxyHandler
from llm_command_model import LLMCommandModel,NoRedirect,validate_endpoint,MAX_RESPONSE
from remote_sandbox import decode,id_arg

TOKEN=re.compile(r"[A-Za-z0-9_-]{43}")

def validate_bootstrap(value):
    if not isinstance(value,str) or not 24<=len(value)<=256 or not value.isascii() or any(ord(c)<=32 or ord(c)==127 for c in value):
        raise ValueError("invalid workload bootstrap")
    return value


def validate_broker(base):
    u=urlsplit(base)
    if not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment or u.path not in ("","/") or not (u.scheme=="https" or u.scheme=="http" and u.hostname=="127.0.0.1"):
        raise ValueError("broker must be HTTPS or explicit loopback lab")
    _=u.port
    return base.rstrip("/")


def reservation_claim(lease,req):
    if type(lease.epoch) is not int or not 1<=lease.epoch<=2**63-1:raise ValueError("invalid epoch")
    return {"run_id":id_arg(lease.run_id),"worker":id_arg(lease.worker),"epoch":lease.epoch,"request_id":id_arg(req)}


class BrokerModel(LLMCommandModel):
    def __init__(self,profile,tools,broker,bootstrap):
        # Match the immutable upstream Profile for the existing validator;
        # only the broker has an upstream transport or provider credential.
        self.url=validate_endpoint(profile.base_url)
        self.model=profile.model;self.tools=tools
        self.max_completion_tokens=profile.max_completion_tokens;self.max_context_bytes=profile.max_context_bytes
        self.broker=validate_broker(broker);self._bootstrap=validate_bootstrap(bootstrap)
        self.opener=build_opener(ProxyHandler({}),NoRedirect())

    def post(self,path,body):
        req=Request(self.broker+path,data=json.dumps(body,separators=(",",":")).encode(),
                    headers={"Authorization":"Bearer "+self._bootstrap,"Content-Type":"application/json"})
        try:
            with self.opener.open(req,timeout=30) as r:raw=r.read(MAX_RESPONSE+1)
            if len(raw)>MAX_RESPONSE:raise ValueError("response limit")
            return decode(raw)
        except Exception:raise RuntimeError("model broker unavailable or denied") from None

    def complete(self,*_):
        raise RuntimeError("durable reservation required")

    def complete_reserved(self,lease,req,phase,history,settle):
        claimed=reservation_claim(lease,req)
        grant=self.post("/identity/grant",claimed)
        if set(grant)!={"capability","expires_at"} or not isinstance(grant["capability"],str) or not TOKEN.fullmatch(grant["capability"]):
            raise ValueError("invalid capability")
        result=self.post("/model/complete",{"capability":grant["capability"]})
        if set(result)!={"reason","message","response_id","usage"}:raise ValueError("invalid broker response")
        settle(result["response_id"],result["usage"])
        return result["reason"],result["message"]
