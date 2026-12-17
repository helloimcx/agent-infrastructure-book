"""Actual HTTP transport, role boundaries, loss/restart and receipt validation."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError

from managed_driver import DriverRegistry
from remote_sandbox import RemoteDriver,TransportUnavailable,ProviderRejected,ProtocolViolation,MAX_REQUEST
from sandbox_http_service import make_provider_server
from test_project_runner import payload
from workspace_tools import digest,canonical

CONTROL="test-control-only-123456"
WORKER="test-worker-only-1234567"
RID="a"*32;RUN="b"*32;OID=RUN+":1:0"

class RunningServer:
    def __init__(self,root,after=lambda method,result:False,port=0):
        self.server=make_provider_server(root,CONTROL,WORKER,port=port,after_effect=after)
        self.port=self.server.server_address[1];self.url=f"http://127.0.0.1:{self.port}"
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={"poll_interval":.02},daemon=True);self.thread.start()
    def close(self): self.server.shutdown();self.server.server_close();self.thread.join(5)
    def client(self,role,expected=None): return RemoteDriver(self.url,CONTROL if role=="control" else WORKER,role,expected,allow_http=True,timeout=3)

class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.driver=DriverRegistry(self.root,True);self.addCleanup(self.driver.close)
        self.drop=set();self.server=RunningServer(self.root,lambda m,r:m in self.drop);self.addCleanup(self.close_server)
        self.control=self.server.client("control",self.driver.identity);self.worker=self.server.client("worker",self.driver.identity)
    def close_server(self):
        if self.server: self.server.close();self.server=None
    def raw(self,req,token=CONTROL):
        body=canonical(req).encode() if isinstance(req,dict) else req
        with urlopen(Request(self.server.url+"/v1/rpc",data=body,headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"}),timeout=3) as r:
            return json.loads(r.read())
    def envelope(self,method,args): return dict(version=1,request_id="d"*32,provider_id=self.driver.identity,method=method,args=args)
    def assert_http(self,status,req,token=CONTROL):
        with self.assertRaises(HTTPError) as cm: self.raw(req,token)
        self.assertEqual(cm.exception.code,status);cm.exception.close()
    def test_role_auth_and_scope(self):
        req=self.envelope("lifecycle",dict(resource_id=RID,run_id=RUN,epoch=1,action="create",identity=None))
        self.assert_http(401,req,"invalid-token");self.assert_http(403,req,WORKER)
        self.assertIsNone(self.driver.row(RID))
        j=self.control.lifecycle(RID,RUN,1,"create")
        op=self.envelope("lookup",dict(resource_id=RID,run_id=RUN,identity=j,epoch=1,operation_id=OID))
        self.assert_http(403,op,CONTROL)
        self.assert_http(400,{**op,"args":{**op["args"],"operation_id":"other:op"}},WORKER)
        self.assertIsNone(self.worker.invoke(RID,RUN,j,1,"lookup",OID))
    def test_request_limits_and_bad_payload(self):
        self.assert_http(413,b"x"*(MAX_REQUEST+1));self.assert_http(400,b'{"version":1,"version":1}')
        j=self.control.lifecycle(RID,RUN,1,"create");p=payload()
        req=self.envelope("submit",dict(resource_id=RID,run_id=RUN,identity=j,epoch=1,operation_id=OID,digest="bad",payload=p))
        self.assert_http(400,req,WORKER);self.assertIsNone(self.worker.invoke(RID,RUN,j,1,"lookup",OID))
    def test_real_execution_network_report_and_cancel(self):
        j=self.control.lifecycle(RID,RUN,1,"create");p=payload(False)
        first=self.worker.invoke(RID,RUN,j,1,"submit",OID,digest(p),p)
        self.assertEqual(self.worker.invoke(RID,RUN,j,2,"submit",OID,digest(p),p),first)
        self.assertEqual(self.driver.pump(),1)
        result=self.worker.invoke(RID,RUN,j,3,"lookup",OID)
        self.assertEqual(result["execution_id"],first["execution_id"]);self.assertEqual(result["result"]["status"],"failed")
        other=RUN+":2:0";canceled=self.worker.invoke(RID,RUN,j,4,"cancel",other,digest(p),p)
        self.assertEqual(canceled["state"],"canceled");self.assertEqual(self.worker.invoke(RID,RUN,j,4,"submit",other,digest(p),p),canceled)
        with self.assertRaises(ProviderRejected): self.worker.invoke(RID,RUN,j,2,"lookup",OID)
        self.control.lifecycle(RID,RUN,2,"destroy",j)
        with self.assertRaises(ProviderRejected): self.worker.invoke(RID,RUN,j,5,"lookup",OID)
    def test_response_loss_create_submit_destroy(self):
        self.drop.add("lifecycle")
        with self.assertRaises(TransportUnavailable): self.control.lifecycle(RID,RUN,1,"create")
        j=self.driver.row(RID)["identity"];self.drop.clear()
        self.assertEqual(self.control.lifecycle(RID,RUN,2,"create"),j)
        self.drop.add("submit");p=payload()
        with self.assertRaises(TransportUnavailable): self.worker.invoke(RID,RUN,j,1,"submit",OID,digest(p),p)
        self.drop.clear();receipt=self.worker.invoke(RID,RUN,j,2,"lookup",OID)
        self.assertEqual(receipt["state"],"pending");self.driver.pump()
        self.assertEqual(self.worker.invoke(RID,RUN,j,3,"lookup",OID)["execution_id"],receipt["execution_id"])
        self.drop.add("lifecycle")
        with self.assertRaises(TransportUnavailable): self.control.lifecycle(RID,RUN,3,"destroy",j)
        self.drop.clear();self.assertIsNone(self.control.lifecycle(RID,RUN,4,"destroy",j))
        self.assertEqual(self.driver.row(RID)["state"],"destroyed")
    def test_restart_same_origin_and_pinned_identity(self):
        j=self.control.lifecycle(RID,RUN,1,"create");p=payload();receipt=self.worker.invoke(RID,RUN,j,1,"submit",OID,digest(p),p)
        port=self.server.port;self.close_server()
        with self.assertRaises(TransportUnavailable): self.worker.invoke(RID,RUN,j,2,"lookup",OID)
        self.server=RunningServer(self.root,port=port)
        self.assertEqual(self.worker.invoke(RID,RUN,j,2,"lookup",OID),receipt)
        other=self.root/"other"
        with closing(DriverRegistry(other,True)): pass
        self.close_server();self.server=RunningServer(other,port=port)
        with self.assertRaises(ProviderRejected): self.worker.invoke(RID,RUN,j,3,"lookup",OID)
    def test_process_restart_durable_receipt(self):
        port=self.server.port;self.close_server();env={**os.environ,"AGENT_PROVIDER_CONTROL_TOKEN":CONTROL,"AGENT_PROVIDER_WORKER_TOKEN":WORKER}
        command=[sys.executable,str(Path(__file__).with_name("sandbox_http_service.py")),"--root",str(self.root),"--port",str(port),"--allow-insecure-http"]
        def start():
            process=subprocess.Popen(command,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: (process.kill(),process.wait()) if process.poll() is None else None)
            for _ in range(100):
                try:
                    with urlopen(f"http://127.0.0.1:{port}/healthz",timeout=.2): return process
                except OSError: time.sleep(.03)
            self.fail("provider did not start")
        process=start();j=self.control.lifecycle(RID,RUN,1,"create");p=payload();receipt=self.worker.invoke(RID,RUN,j,1,"submit",OID,digest(p),p)
        process.kill();process.wait(timeout=5)
        with self.assertRaises(TransportUnavailable): self.worker.invoke(RID,RUN,j,2,"lookup",OID)
        process=start();self.driver.pump()
        result=self.worker.invoke(RID,RUN,j,2,"lookup",OID)
        self.assertEqual(result["execution_id"],receipt["execution_id"]);self.assertEqual(result["result"]["status"],"passed")
        process.terminate();process.wait(timeout=5)
    def test_response_correlation_and_no_redirect(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        expected=self.driver.identity;calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(req["method"])
                if req["method"]=="identity":
                    obj=dict(version=1,request_id=req["request_id"],request_digest=digest(req),provider_id=expected,method="identity",result=expected)
                elif req["args"]["action"]=="destroy":
                    self.send_response(302);self.send_header("Location",self.server.origin+"/redirected");self.send_header("Content-Length","0");self.end_headers();return
                else:
                    obj=dict(version=1,request_id="0"*32,request_digest=digest(req),provider_id=expected,method="lifecycle",result="f"*32)
                body=canonical(obj).encode();self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            server.origin=f"http://127.0.0.1:{server.server_address[1]}"
            t=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.01},daemon=True);t.start()
            try:
                c=RemoteDriver(server.origin,CONTROL,"control",expected,allow_http=True)
                with self.assertRaises(ProtocolViolation): c.lifecycle(RID,RUN,1,"create")
                with self.assertRaises(ProviderRejected): c.lifecycle(RID,RUN,2,"destroy","a"*32)
                self.assertEqual(calls,["identity","lifecycle","lifecycle"])
            finally: server.shutdown();t.join(3)

    def test_tls_verified_connection_and_untrusted_certificate(self):
        import ssl
        self.close_server();cert=self.root/"cert.pem";private=self.root/"key.pem"
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1","-out",str(cert),"-keyout",str(private)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,private)
        with make_provider_server(self.root,CONTROL,WORKER,port=0,tls_context=tls) as server:
            url=f"https://127.0.0.1:{server.server_address[1]}"
            t=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.01},daemon=True);t.start()
            try:
                with self.assertRaises(ProtocolViolation): RemoteDriver(url,WORKER,"worker",self.driver.identity)
                ctx=ssl.create_default_context(cafile=str(cert))
                c=RemoteDriver(url,CONTROL,"control",self.driver.identity,ssl_context=ctx)
                self.assertEqual(c.identity,self.driver.identity)
                self.assertEqual(c.lifecycle(RID,RUN,1,"create"),self.driver.row(RID)["identity"])
            finally: server.shutdown();t.join(3)

    def test_http_explicit_and_identity_auth(self):
        with self.assertRaises(ValueError): RemoteDriver(self.server.url,WORKER,"worker")
        with self.assertRaises(ProviderRejected): RemoteDriver(self.server.url,"invalid-token-12345678","worker",allow_http=True)
        with self.assertRaises(ProviderRejected): self.server.client("worker","0"*32)
