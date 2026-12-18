"""Trusted operator grants and immutable tenant addresses (stdlib only)."""
import hashlib
import hmac
import re
from dataclasses import dataclass
from remote_sandbox import id_arg
from workspace_tools import digest

IDENT=re.compile(r"[a-z][a-z0-9_]{0,23}")
HEX=re.compile(r"[a-f0-9]{64}")


def identifier(value):
    if not isinstance(value,str) or not IDENT.fullmatch(value):raise ValueError("invalid tenant scope identifier")
    return value


def schema_for(tenant):return "agent_tenant_"+identifier(tenant)


@dataclass(frozen=True)
class Principal:
    tenant:str
    user:str
    project:str
    def __post_init__(self):
        for value in (self.tenant,self.user,self.project):identifier(value)
    def key(self,key):
        if not isinstance(key,str) or not 1<=len(key)<=128 or not key.isascii() or any(ord(c)<33 or ord(c)>126 for c in key):
            raise ValueError("invalid scoped idempotency key")
        return digest({"tenant":self.tenant,"user":self.user,"project":self.project,"key":key})


@dataclass(frozen=True)
class Cell:
    tenant:str
    cluster_id:str
    profile_version:str
    max_outstanding:int
    max_model_requests:int
    def __post_init__(self):
        identifier(self.tenant);id_arg(self.cluster_id)
        if not isinstance(self.profile_version,str) or not HEX.fullmatch(self.profile_version):raise ValueError("invalid profile digest")
        if type(self.max_outstanding) is not int or not 1<=self.max_outstanding<=1024 or type(self.max_model_requests) is not int or not 1<=self.max_model_requests<=1000000:
            raise ValueError("invalid tenant quota")
    @property
    def schema(self):return schema_for(self.tenant)


def token_digest(token):
    if not isinstance(token,str) or not 32<=len(token)<=256 or not token.isascii() or any(ord(c)<33 or ord(c)>126 for c in token):
        raise ValueError("invalid bearer credential")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class Grants:
    """Operator-supplied static hashes, not public self-service membership."""
    def __init__(self,raw):
        if not isinstance(raw,list) or not 1<=len(raw)<=1024:raise ValueError("invalid grants")
        self.entries=[]
        for item in raw:
            if not isinstance(item,dict) or set(item)!={"tenant","user","project","token_sha256"}:raise ValueError("invalid grant")
            sha=item["token_sha256"]
            if not isinstance(sha,str) or not HEX.fullmatch(sha) or any(hmac.compare_digest(sha,x[0]) for x in self.entries):raise ValueError("duplicate or invalid credential digest")
            self.entries.append((sha,Principal(item["tenant"],item["user"],item["project"])))
        self.entries=tuple(self.entries)

    def authenticate(self,authorization):
        if not isinstance(authorization,str) or not authorization.startswith("Bearer "):return None
        try:sha=token_digest(authorization[7:])
        except ValueError:return None
        principal=None
        for expected,scope in self.entries:
            if hmac.compare_digest(sha,expected):principal=scope
        return principal
