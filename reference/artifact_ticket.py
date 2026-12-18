"""Short-lived, audience- and principal-bound delivery capability."""
import base64
import hashlib
import hmac
import time
from dataclasses import asdict
from remote_sandbox import decode,id_arg
from tenant_contract import HEX,Principal
from workspace_tools import canonical

AUDIENCE="agent-artifact-read-v1"


def encode(data):return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode64(value):
    if not isinstance(value,str) or not value or not value.isascii():raise ValueError("invalid encoding")
    data=base64.b64decode(value+"="*(-len(value)%4),altchars=b"-_",validate=True)
    if encode(data)!=value:raise ValueError("noncanonical encoding")
    return data


class Tickets:
    def __init__(self,key,ttl=60,clock=time.time):
        if not isinstance(key,bytes) or len(key)<32 or type(ttl) is not int or not 1<=ttl<=120:raise ValueError("invalid signing key or lifetime")
        self.key,self.ttl,self.clock=key,ttl,clock

    def issue(self,principal,rid,sha):
        id_arg(rid)
        if not isinstance(sha,str) or not HEX.fullmatch(sha):raise ValueError("invalid digest")
        now=int(self.clock())
        claims={"aud":AUDIENCE,"scope":asdict(principal),"run_id":rid,"digest":sha,"iat":now,"exp":now+self.ttl}
        payload=encode(canonical(claims).encode("utf-8"))
        mac=hmac.digest(self.key,(AUDIENCE+"."+payload).encode("ascii"),"sha256")
        return payload+"."+encode(mac),claims["exp"]

    def verify(self,ticket,principal):
        if not isinstance(ticket,str) or len(ticket)>2048 or not ticket.isascii():raise ValueError("invalid delivery ticket")
        try:
            payload,signature=ticket.split(".")
            expected=hmac.digest(self.key,(AUDIENCE+"."+payload).encode("ascii"),"sha256")
            if not hmac.compare_digest(decode64(signature),expected):raise ValueError("invalid signature")
            c=decode(decode64(payload))
            if set(c)!={"aud","scope","run_id","digest","iat","exp"} or c["aud"]!=AUDIENCE or c["scope"]!=asdict(principal):raise ValueError("scope mismatch")
            if type(c["iat"]) is not int or type(c["exp"]) is not int or not 1<=c["exp"]-c["iat"]<=self.ttl or not c["iat"]<=int(self.clock())<c["exp"]:raise ValueError("expired or invalid ticket")
            id_arg(c["run_id"])
            if not isinstance(c["digest"],str) or not HEX.fullmatch(c["digest"]):raise ValueError("invalid digest")
            return c["run_id"],c["digest"]
        except (TypeError,KeyError,UnicodeError,ValueError):raise ValueError("invalid delivery ticket") from None
