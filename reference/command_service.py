"""Authenticated host-only command gateway + separate supervisor process.

Explicit local Unix Docker Engine. The old fixed-suite RPC is not modified.
"""
import argparse
import base64
import os
import ssl
import time
from contextlib import closing

from command_contract import validate_command_request,MAX_LOG
from command_registry import CommandRegistry,TERMINAL,ACTIVE
from docker_backend import DockerBackend,CID,IMAGE
from remote_sandbox import RemoteDriver,ProtocolViolation,id_arg
from sandbox_http_service import make_provider_server


class CommandRemoteDriver(RemoteDriver):
    request_validator=staticmethod(validate_command_request)

    def capabilities(self):
        c=self._rpc("capabilities",{})
        try:
            if set(c)!={"contract","provider_id","image_id","capacity","ready"} or c["contract"]!="project-command-v1" or c["provider_id"]!=self.identity or not IMAGE.fullmatch(c["image_id"]) or type(c["capacity"]) is not int or not 1<=c["capacity"]<=16 or type(c["ready"]) is not bool:raise ValueError("invalid capability")
        except (ValueError,KeyError,TypeError):raise ProtocolViolation("invalid command provider capability") from None
        return c

    def invoke(self,rid,run_id,identity,epoch,action,oid,*args):
        receipt=super().invoke(rid,run_id,identity,epoch,action,oid,*args)
        if receipt is None:return None
        try:
            if set(receipt)!={"operation_id","digest","execution_id","state","result"}:raise ValueError("receipt schema")
            id_arg(receipt["execution_id"])
            if receipt["state"] not in ACTIVE+TERMINAL+("unknown",):raise ValueError("state")
            r=receipt["result"]
            if set(r)!={"container_id","exit_code","oom","log_b64","log_truncated"}:raise ValueError("result schema")
            if r["container_id"] is not None and not CID.fullmatch(r["container_id"]):raise ValueError("container id")
            if r["exit_code"] is not None and (type(r["exit_code"]) is not int or not 0<=r["exit_code"]<=255):raise ValueError("exit code")
            if type(r["oom"]) is not bool or type(r["log_truncated"]) is not bool:raise ValueError("flags")
            if len(base64.b64decode(r["log_b64"],validate=True))>MAX_LOG:raise ValueError("log bound")
        except (ValueError,KeyError,TypeError):raise ProtocolViolation("invalid command receipt") from None
        return receipt

    def read_output(self,rid,run_id,identity,epoch,oid,offset=0,execution_id=None):
        # A polling cursor in the retained byte prefix; no SSE or full log archive.
        if type(offset) is not int or not 0<=offset<=MAX_LOG or (offset and execution_id is None):raise ValueError("invalid cursor")
        result=self.invoke(rid,run_id,identity,epoch,"lookup",oid)
        if result is None:return None
        if execution_id is not None and result["execution_id"]!=execution_id:raise ProtocolViolation("execution identity changed")
        data=base64.b64decode(result["result"]["log_b64"],validate=True)
        if offset>len(data):raise ProtocolViolation("output cursor beyond retained prefix")
        return {"execution_id":result["execution_id"],"state":result["state"],"data":data[offset:],
                "next_offset":len(data),"truncated":result["result"]["log_truncated"]}


def command_server(root,backend,capacity,control_token,worker_token,**kwargs):
    return make_provider_server(root,control_token,worker_token,
        registry_factory=lambda root:CommandRegistry(root,backend,capacity),request_validator=validate_command_request,**kwargs)


def main():
    p=argparse.ArgumentParser();p.add_argument("--role",choices=("init","server","supervisor"),required=True)
    p.add_argument("--root",required=True);p.add_argument("--image",required=True,help="trusted local sha256 image ID")
    p.add_argument("--socket",default="/var/run/docker.sock");p.add_argument("--capacity",type=int,default=2)
    p.add_argument("--bind",default="127.0.0.1");p.add_argument("--port",type=int,default=8781);p.add_argument("--cert");p.add_argument("--key");p.add_argument("--allow-insecure-http",action="store_true")
    a=p.parse_args();backend=DockerBackend(a.image,a.socket)
    if a.role=="init":
        with closing(CommandRegistry(a.root,backend,a.capacity,initialize=True)) as d:print(d.identity)
    elif a.role=="supervisor":
        with closing(CommandRegistry(a.root,backend,a.capacity)) as d:
            while True:d.pump();time.sleep(.1)
    else:
        tls=None
        if a.cert and a.key:
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.minimum_version=ssl.TLSVersion.TLSv1_2;tls.load_cert_chain(a.cert,a.key)
        elif a.cert or a.key or not a.allow_insecure_http or a.bind!="127.0.0.1":p.error("TLS required except explicit loopback lab HTTP")
        with command_server(a.root,backend,a.capacity,os.environ["AGENT_PROVIDER_CONTROL_TOKEN"],os.environ["AGENT_PROVIDER_WORKER_TOKEN"],host=a.bind,port=a.port,tls_context=tls) as s:s.serve_forever()


if __name__=="__main__":main()
