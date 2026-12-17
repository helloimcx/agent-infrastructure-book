"""Authenticated command capability discovery and identity-pinned node routing."""
from cluster_nodes import NodeBinding,NodeRouter,validate_tokens
from command_service import CommandRemoteDriver
from docker_backend import IMAGE
from remote_sandbox import ProviderRejected,TransportUnavailable,ProtocolViolation


def verify(client,capacity,image_id):
    c=client.capabilities()
    if capacity!=c["capacity"] or image_id!=c["image_id"]:raise ProviderRejected("command capacity or image identity differs")
    return c["ready"]


def discover_commands(nodes,tokens,image_id,allow_http=False):
    if not IMAGE.fullmatch(image_id):raise ValueError("immutable image ID required")
    tokens=validate_tokens(nodes,tokens);bindings=[]
    for n in nodes:
        client=CommandRemoteDriver(n.url,tokens[n.node_id],"control",allow_http=allow_http,timeout=3)
        verify(client,n.capacity,image_id) # readiness is separately sampled by monitor
        bindings.append(NodeBinding(n.node_id,n.url,n.capacity,client.identity))
    if len({b.provider_id for b in bindings})!=len(bindings):raise ValueError("duplicate command registry")
    return bindings


class CommandNodeRouter(NodeRouter):
    driver_class=CommandRemoteDriver

    def __init__(self,cluster_id,bindings,tokens,role,route,image_id,allow_http=False):
        super().__init__(cluster_id,bindings,tokens,role,route,allow_http)
        if not IMAGE.fullmatch(image_id):raise ValueError("invalid image identity")
        self.image_id=image_id;self.checked=set()

    def _client(self,rid,run_id):
        client=super()._client(rid,run_id)
        if client.identity not in self.checked:
            b=next(x for x in self.bindings.values() if x.provider_id==client.identity)
            verify(client,b.capacity,self.image_id)
            self.checked.add(client.identity)
        return client


def probe_command(binding,token,allow_http,image_id):
    try:
        client=CommandRemoteDriver(binding.url,token,"worker",binding.provider_id,allow_http=allow_http,timeout=3)
        return "healthy" if verify(client,binding.capacity,image_id) else "unavailable"
    except TransportUnavailable:return "unavailable"
    except (ProviderRejected,ProtocolViolation,ValueError):return "quarantined"
