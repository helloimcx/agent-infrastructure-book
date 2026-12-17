"""Bounded authenticated RPC client for the managed Sandbox provider.

No implicit retries for effectful calls. The caller owns the durable recovery
policy. HTTPS is required unless explicitly enabled for a trusted lab network.
"""
import http.client
import json
import math
import re
import ssl
import uuid
from typing import Protocol
from urllib.error import HTTPError,URLError
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler,HTTPSHandler

from project_manifest import validate_manifest
from workspace_tools import canonical,digest

HEX32=re.compile(r"[a-f0-9]{32}")
OID=re.compile(r"[A-Za-z0-9:_-]{1,160}")
TOKEN=re.compile(r"[A-Za-z0-9_.~-]{16,256}")
MAX_REQUEST=262144
MAX_RESPONSE=32768
MAX_EPOCH=2**63-1


class ManagedDriver(Protocol):
    """Adapter contract required for a provisioner with stable identity/fencing."""
    identity: str
    def lifecycle(self,rid,run_id,epoch,action,expected=None): ...
    def invoke(self,rid,run_id,identity,epoch,action,oid,*args): ...


class TransportUnavailable(RuntimeError): pass
class ProviderRejected(ValueError): pass
class ProtocolViolation(ValueError): pass


def token_arg(token):
    if not isinstance(token,str) or not TOKEN.fullmatch(token): raise ValueError("invalid service token")
    return token


def id_arg(value):
    if not isinstance(value,str) or not HEX32.fullmatch(value): raise ValueError("invalid identity")
    return value


def decode(data):
    def pairs(seq):
        result={}
        for k,v in seq:
            if k in result: raise ValueError("duplicate JSON key")
            result[k]=v
        return result
    def invalid(_): raise ValueError("invalid JSON constant")
    return json.loads(data.decode("utf-8"),object_pairs_hook=pairs,parse_constant=invalid)


def validate_request(req,role,provider_id):
    if not isinstance(req,dict) or set(req)!={"version","request_id","provider_id","method","args"} or type(req["version"]) is not int or req["version"]!=1:
        raise ValueError("invalid RPC envelope")
    id_arg(req["request_id"]);method=req["method"];a=req["args"]
    if method=="identity":
        if a!={} or req["provider_id"] not in (None,provider_id): raise ValueError("identity mismatch")
        return
    if req["provider_id"]!=provider_id: raise ProviderRejected("provider identity mismatch")
    if method=="lifecycle":
        if role!="control": raise PermissionError("role")
        if not isinstance(a,dict) or set(a)!={"resource_id","run_id","epoch","action","identity"}: raise ValueError("invalid lifecycle request")
        if a["action"]=="create" and a["identity"] is None: pass
        elif a["action"]=="destroy": id_arg(a["identity"])
        else: raise ValueError("invalid lifecycle action")
    elif method in ("submit","lookup","cancel"):
        if role!="worker": raise PermissionError("role")
        expected={"resource_id","run_id","identity","epoch","operation_id"}
        if method!="lookup": expected|={"digest","payload"}
        if not isinstance(a,dict) or set(a)!=expected: raise ValueError("invalid operation request")
        id_arg(a["identity"])
        oid=a["operation_id"]
        if not isinstance(oid,str) or not OID.fullmatch(oid) or not isinstance(a["run_id"],str) or not oid.startswith(a["run_id"]+":"):
            raise ValueError("invalid operation scope")
        if method!="lookup":
            validate_manifest(a["payload"])
            if digest(a["payload"])!=a["digest"]: raise ValueError("invalid snapshot digest")
    else: raise ValueError("unknown RPC method")
    id_arg(a["run_id"]);id_arg(a["resource_id"])
    if type(a["epoch"]) is not int or not 1<=a["epoch"]<=MAX_EPOCH: raise ValueError("invalid fencing epoch")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kw): return None


class RemoteDriver:
    request_validator=staticmethod(validate_request)

    def __init__(self,url,token,role,expected_identity=None,allow_http=False,timeout=10,ssl_context=None):
        p=urlsplit(url)
        if p.scheme not in ("http","https") or not p.hostname or p.username or p.password or p.path not in ("","/") or p.query or p.fragment or (p.scheme=="http" and not allow_http):
            raise ValueError("HTTPS provider origin required (HTTP only for explicit lab use)")
        if role not in ("control","worker") or type(timeout) not in (int,float) or not math.isfinite(timeout) or not 0<timeout<=30:
            raise ValueError("invalid RPC client configuration")
        self.url=url.rstrip("/")+"/v1/rpc";self.token=token_arg(token);self.role=role;self.timeout=timeout
        self.opener=build_opener(ProxyHandler({}),NoRedirect(),HTTPSHandler(context=ssl_context or ssl.create_default_context()))
        self.identity=id_arg(expected_identity) if expected_identity is not None else None
        result=self._rpc("identity",{})
        self.identity=id_arg(result)

    def _rpc(self,method,args):
        req={"version":1,"request_id":uuid.uuid4().hex,"provider_id":self.identity,"method":method,"args":args}
        self.request_validator(req,self.role,self.identity)
        body=canonical(req).encode("utf-8")
        if len(body)>MAX_REQUEST: raise ValueError("request too large")
        r=Request(self.url,data=body,headers={"Content-Type":"application/json","Authorization":"Bearer "+self.token},method="POST")
        try:
            with self.opener.open(r,timeout=self.timeout) as response:
                if response.status!=200 or response.headers.get_content_type()!="application/json": raise ProtocolViolation("unexpected response")
                lengths=response.headers.get_all("Content-Length",[])
                if len(lengths)!=1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0])>9 or response.headers.get("Transfer-Encoding"):
                    raise ProtocolViolation("invalid response framing")
                length=int(lengths[0])
                if not 0<length<=MAX_RESPONSE: raise ProtocolViolation("invalid response size")
                raw=response.read(length+1)
                if len(raw)!=length: raise TransportUnavailable("truncated provider response")
        except HTTPError as exc:
            status=exc.code;exc.close()
            if status in (429,502,503,504): raise TransportUnavailable("provider temporarily unavailable") from None
            raise ProviderRejected("provider rejected RPC (HTTP %d)"%status) from None
        except URLError as exc:
            if isinstance(exc.reason,ssl.SSLError): raise ProtocolViolation("TLS verification failed") from None
            raise TransportUnavailable("provider connection unavailable") from None
        except ssl.SSLError: raise ProtocolViolation("TLS verification failed") from None
        except (OSError,http.client.HTTPException): raise TransportUnavailable("provider response unavailable") from None
        if len(raw)>MAX_RESPONSE: raise ProtocolViolation("response too large")
        try:
            res=decode(raw)
            if not isinstance(res,dict) or set(res)!={"version","request_id","request_digest","provider_id","method","result"} or type(res["version"]) is not int or res["version"]!=1 or res["request_id"]!=req["request_id"] or res["request_digest"]!=digest(req) or res["method"]!=method:
                raise ValueError("response correlation mismatch")
            identity=id_arg(res["provider_id"])
            if self.identity is not None and identity!=self.identity: raise ValueError("provider changed")
            result=res["result"]
            if method=="identity" and result!=identity: raise ValueError("identity result mismatch")
            if method=="lifecycle":
                if args["action"]=="create": id_arg(result)
                elif result is not None: raise ValueError("destroy result mismatch")
            if method in ("submit","lookup","cancel"):
                if result is None and method!="lookup": raise ValueError("missing operation receipt")
                if result is not None and (not isinstance(result,dict) or result.get("operation_id")!=args["operation_id"] or (method!="lookup" and result.get("digest")!=args["digest"])):
                    raise ValueError("operation result mismatch")
        except (ValueError,TypeError,UnicodeError,RecursionError,KeyError) as exc:
            raise ProtocolViolation("invalid provider receipt") from None
        return result

    def lifecycle(self,rid,run_id,epoch,action,expected=None):
        return self._rpc("lifecycle",dict(resource_id=rid,run_id=run_id,epoch=epoch,action=action,identity=expected))

    def invoke(self,rid,run_id,identity,epoch,action,oid,*args):
        a=dict(resource_id=rid,run_id=run_id,identity=identity,epoch=epoch,operation_id=oid)
        if action in ("submit","cancel"):
            sha,payload=args;a.update(digest=sha,payload=payload)
        elif action!="lookup" or args: raise ValueError("unknown operation")
        return self._rpc(action,a)
