"""Authenticated provider-side HTTP service; no PG or model credentials.

Only fixed lifecycle and ProjectJournal actions. For isolated lab networks;
production requires TLS, service identity and bounded ingress infrastructure.
"""
import argparse
import hmac
import os
import socket
import sqlite3
import ssl
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

from managed_driver import DriverRegistry
from sandbox_pool import LeaseLost
from remote_sandbox import (MAX_REQUEST,MAX_RESPONSE,token_arg,decode,validate_request,ProviderRejected)
from workspace_tools import canonical,digest


class BoundedServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,*args):
        self.slots=threading.BoundedSemaphore(32)
        super().__init__(*args)
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request);return
        try: super().process_request(request,client_address)
        except BaseException: self.slots.release();raise
    def handle_error(self,request,client_address):
        # TLS handshake rejection or client disconnect must not dump raw exceptions.
        pass
    def process_request_thread(self,*args):
        try: super().process_request_thread(*args)
        finally: self.slots.release()


def make_provider_server(root,control_token,worker_token,host="127.0.0.1",port=8780,after_effect=lambda method,result:False,tls_context=None,registry_factory=DriverRegistry,request_validator=validate_request):
    credentials={"control":token_arg(control_token).encode(),"worker":token_arg(worker_token).encode()}
    if credentials["control"]==credentials["worker"]: raise ValueError("role tokens must differ")
    with closing(registry_factory(root)) as driver: identity=driver.identity

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup();self.connection.settimeout(20)
        def log_message(self,*args): pass  # Never log credentials, payload, or raw exceptions.
        def _send(self,status,obj):
            body=canonical(obj).encode("utf-8")
            if len(body)>MAX_RESPONSE: status=500;body=b'{"error":"response_limit"}'
            try:
                self.send_response(status);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)))
                self.send_header("Connection","close");self.end_headers();self.wfile.write(body)
            except OSError: pass
        def do_GET(self):
            if self.path=="/healthz":
                try:
                    with closing(registry_factory(root)) as d:
                        if d.identity!=identity: raise ValueError("identity changed")
                    self._send(200,{"ok":True})
                except (OSError,ValueError,sqlite3.Error): self._send(503,{"error":"unavailable"})
            else: self._send(404,{"error":"not_found"})
        def do_POST(self):
            if self.path!="/v1/rpc": self._send(404,{"error":"not_found"});return
            roles=[];auth=self.headers.get_all("Authorization",[])
            if len(auth)==1 and auth[0].startswith("Bearer "):
                received=auth[0][7:].encode("latin-1")
                roles=[role for role,token in credentials.items() if hmac.compare_digest(received,token)]
            if len(roles)!=1: self._send(401,{"error":"unauthorized"});return
            try:
                lengths=self.headers.get_all("Content-Length",[])
                if len(lengths)!=1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0])>9 or self.headers.get("Transfer-Encoding") or self.headers.get_content_type()!="application/json":
                    raise ValueError("invalid HTTP framing")
                length=int(lengths[0])
                if not 0<length<=MAX_REQUEST: self._send(413,{"error":"request_limit"});return
                data=self.rfile.read(length)
                if len(data)!=length: raise ValueError("truncated request")
                req=decode(data);request_validator(req,roles[0],identity);a=req["args"];method=req["method"]
                with closing(registry_factory(root)) as d:
                    if d.identity!=identity: raise ProviderRejected("provider replaced")
                    if method=="identity": result=identity
                    elif method=="capabilities": result=d.capabilities()
                    elif method=="lifecycle": result=d.lifecycle(a["resource_id"],a["run_id"],a["epoch"],a["action"],a["identity"])
                    else:
                        args=() if method=="lookup" else (a["digest"],a["payload"])
                        result=d.invoke(a["resource_id"],a["run_id"],a["identity"],a["epoch"],method,a["operation_id"],*args)
                # Test-only injection after durable effect, before sending any bytes.
                if after_effect(method,result):
                    self.close_connection=True
                    try: self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError: pass
                    return
                self._send(200,{"version":1,"request_id":req["request_id"],"request_digest":digest(req),"provider_id":identity,"method":method,"result":result})
            except PermissionError: self._send(403,{"error":"forbidden"})
            except (LeaseLost,ProviderRejected): self._send(409,{"error":"binding_conflict"})
            except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OverflowError): self._send(400,{"error":"invalid_request"})
            except (OSError,sqlite3.Error): self._send(503,{"error":"unavailable"})
            except Exception: self._send(500,{"error":"internal"})
    server=BoundedServer((host,port),Handler)
    if tls_context is not None:
        try: server.socket=tls_context.wrap_socket(server.socket,server_side=True,do_handshake_on_connect=False)
        except BaseException: server.server_close();raise
    return server


def main():
    p=argparse.ArgumentParser();p.add_argument("--root",default="/spool");p.add_argument("--bind",default="127.0.0.1");p.add_argument("--port",type=int,default=8780);p.add_argument("--allow-insecure-http",action="store_true");p.add_argument("--cert");p.add_argument("--key");a=p.parse_args()
    tls=None
    if a.cert and a.key:
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.minimum_version=ssl.TLSVersion.TLSv1_2;tls.load_cert_chain(a.cert,a.key)
    elif a.cert or a.key or not a.allow_insecure_http: p.error("TLS cert/key required except explicit trusted lab HTTP")
    with make_provider_server(a.root,os.environ["AGENT_PROVIDER_CONTROL_TOKEN"],os.environ["AGENT_PROVIDER_WORKER_TOKEN"],a.bind,a.port,tls_context=tls) as server:
        server.serve_forever()


if __name__=="__main__": main()
