"""Trusted operator node inventory and identity-pinned routing (no PG dependency)."""
import re
from dataclasses import dataclass
from fractions import Fraction
from urllib.parse import urlsplit

from remote_sandbox import RemoteDriver,TransportUnavailable,ProviderRejected,ProtocolViolation,id_arg,token_arg

NODE=re.compile(r"[A-Za-z0-9_-]{1,32}")

@dataclass(frozen=True)
class NodeSpec:
    node_id:str
    url:str
    capacity:int

@dataclass(frozen=True)
class NodeBinding:
    node_id:str
    url:str
    capacity:int
    provider_id:str


def specs(raw,allow_http=False):
    if not isinstance(raw,list) or not 1<=len(raw)<=16: raise ValueError("invalid node inventory")
    result=[]
    for item in raw:
        if not isinstance(item,dict) or set(item)!={"node_id","url","capacity"}: raise ValueError("invalid node specification")
        name,url,capacity=item["node_id"],item["url"],item["capacity"]
        if not isinstance(name,str) or not NODE.fullmatch(name) or type(capacity) is not int or not 1<=capacity<=32 or not isinstance(url,str): raise ValueError("invalid node fields")
        p=urlsplit(url)
        if p.scheme not in ("http","https") or not p.hostname or p.username or p.password or p.path not in ("","/") or p.query or p.fragment or (p.scheme=="http" and not allow_http): raise ValueError("invalid node origin")
        _=p.port
        result.append(NodeSpec(name,url.rstrip("/"),capacity))
    if len({s.node_id for s in result})!=len(result) or len({s.url for s in result})!=len(result) or sum(s.capacity for s in result)>32:
        raise ValueError("duplicate node/origin or excessive capacity")
    return sorted(result,key=lambda s:s.node_id)


def validate_tokens(nodes,tokens):
    if not isinstance(tokens,dict) or set(tokens)!={n.node_id for n in nodes}: raise ValueError("token map does not match node inventory")
    for value in tokens.values(): token_arg(value)
    if len(set(tokens.values()))!=len(tokens): raise ValueError("node credentials must differ")
    return dict(tokens)


def discover(nodes,tokens,allow_http=False):
    """Explicit initial registration against operator-configured authenticated origins."""
    credentials=validate_tokens(nodes,tokens)
    bindings=[]
    for n in nodes:
        client=RemoteDriver(n.url,credentials[n.node_id],"control",allow_http=allow_http,timeout=3)
        bindings.append(NodeBinding(n.node_id,n.url,n.capacity,id_arg(client.identity)))
    if len({b.provider_id for b in bindings})!=len(bindings): raise ValueError("two nodes share a provider registry")
    return bindings


def choose_node(rows):
    """(node_id,capacity,eligible,active,total). Active includes uncertain resources."""
    available=[(Fraction(active,capacity),total,node) for node,capacity,eligible,active,total in rows if eligible and active<capacity]
    return min(available)[2] if available else None


class NodeRouter:
    """A managed driver whose cluster identity is distinct from each provider ID.

    Binding lookup is trusted DB metadata; endpoints and credentials are pinned to
    operator-configured inventory. Never try another endpoint on RPC failure.
    """
    driver_class=RemoteDriver

    def __init__(self,cluster_id,bindings,tokens,role,route,allow_http=False):
        self.identity=id_arg(cluster_id)
        self.bindings={b.node_id:b for b in bindings}
        if len(self.bindings)!=len(bindings) or len({b.provider_id for b in bindings})!=len(bindings): raise ValueError("duplicate node binding")
        self.tokens=validate_tokens(bindings,tokens);self.role=role;self.route=route;self.allow_http=allow_http;self.clients={}
        if role not in ("control","worker"): raise ValueError("invalid router role")

    def _client(self,rid,run_id):
        # route includes the persisted resource's provider identity, never model input.
        node,provider_id,status=self.route(rid,run_id)
        binding=self.bindings.get(node)
        if not binding or binding.provider_id!=provider_id: raise ProviderRejected("unrecognized resource node binding")
        if status=="quarantined": raise ProviderRejected("node identity/authentication quarantined")
        if node not in self.clients:
            self.clients[node]=self.driver_class(binding.url,self.tokens[node],self.role,binding.provider_id,allow_http=self.allow_http,timeout=3)
        return self.clients[node]

    def lifecycle(self,rid,run_id,epoch,action,expected=None): return self._client(rid,run_id).lifecycle(rid,run_id,epoch,action,expected)
    def invoke(self,rid,run_id,identity,epoch,action,oid,*args): return self._client(rid,run_id).invoke(rid,run_id,identity,epoch,action,oid,*args)


def probe(binding,token,allow_http=False):
    try:
        RemoteDriver(binding.url,token,"worker",binding.provider_id,allow_http=allow_http,timeout=3)
        return "healthy"
    except TransportUnavailable: return "unavailable"
    except (ProviderRejected,ProtocolViolation,ValueError): return "quarantined"
