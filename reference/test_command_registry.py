"""Deterministic crash-window tests of the Docker command state machine."""
import base64
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path

from command_contract import manifest,validate_command
from command_registry import CommandRegistry
from command_service import CommandRemoteDriver,command_server
from docker_backend import EngineUnavailable
from remote_sandbox import ProviderRejected,TransportUnavailable
from sandbox_pool import LeaseLost
from workspace_tools import content_digest,digest

RID="a"*32;RUN="b"*32;OID=RUN+":1:0"
CONTROL="command-control-token-1234";WORKER="command-worker-token-12345"


def files(entries):
    return [dict(path=p,version=1,sha256=content_digest(c),content=c) for p,c in sorted(entries.items())]

def payload(command="python-check",source="x=1\n",timeout=10):
    return manifest(files({"src/module.py":source,"tests/test_module.py":"import unittest\nclass T(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n"}),command,timeout)


class FakeBackend:
    image="sha256:"+"e"*64
    def __init__(self):self.objects={};self.creates=0;self.starts=0;self.fault=None;self.log_fault=False;self.kills=0
    def health(self):return True
    def create(self,name,labels,workspace,command):
        self.creates+=1
        if self.fault=="before-create":self.fault=None;raise EngineUnavailable("lost create")
        cid=f"{self.creates:064x}";self.objects[cid]={"id":cid,"image":self.image,"labels":labels.copy(),"status":"created","exit_code":0,"oom":False,"name":name,"log":b""}
        if self.fault=="after-create":self.fault=None;raise EngineUnavailable("lost create response")
        return cid
    def inspect(self,ref):
        return next((dict(x) for cid,x in self.objects.items() if ref in (cid,x["name"])),None)
    def start(self,cid):
        self.starts+=1
        if self.fault=="before-start":self.fault=None;raise EngineUnavailable("lost start")
        self.objects[cid]["status"]="running"
        if self.fault=="after-start":self.fault=None;raise EngineUnavailable("lost start response")
    def kill(self,cid):self.kills+=1;self.objects[cid].update(status="exited",exit_code=137)
    def remove(self,cid):del self.objects[cid]
    def logs(self,cid):
        if self.log_fault:raise EngineUnavailable("logs unavailable")
        data=self.objects[cid]["log"];return data[:8192],len(data)>8192


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.backend=FakeBackend();self.now=100
        self.reg=CommandRegistry(self.root,self.backend,1,True,lambda:self.now);self.addCleanup(lambda:self.reg.close())
        self.identity=self.reg.lifecycle(RID,RUN,1,"create")
        self.p=payload()
    def invoke(self,action="lookup",epoch=1,oid=OID,p=None):
        p=p or self.p
        return self.reg.invoke(RID,RUN,self.identity,epoch,action,oid,*(() if action=="lookup" else (digest(p),p)))
    def submit(self):return self.invoke("submit")
    def pump(self,n=1):
        for _ in range(n):self.reg.pump()
    def restart(self):
        self.reg.close();self.reg=CommandRegistry(self.root,self.backend,1,clock=lambda:self.now)
    def start(self):self.submit();self.pump(4);self.assertEqual(self.invoke()["state"],"running")
    def actual(self):return next(iter(self.backend.objects.values()))

    def test_contract_rejects_shell_and_traversal(self):
        with self.assertRaises(ValueError):manifest(self.p["files"],"sh -c echo hi")
        bad=dict(self.p,files=files({"../a.py":"x=1"}))
        with self.assertRaises(ValueError):validate_command(bad)
        with self.assertRaises(ValueError):validate_command(dict(self.p,timeout=1000))
        with self.assertRaises(ValueError):validate_command(dict(self.p,manifest_id="0"*64))
    def test_lost_create_and_start_responses_recover_same_container(self):
        first=self.submit();self.backend.fault="after-create";self.pump();self.restart();self.pump()
        self.backend.fault="after-start";self.pump();self.restart();self.pump()
        current=self.invoke("lookup",2)
        self.assertEqual((self.backend.creates,self.backend.starts),(1,1));self.assertEqual(current["execution_id"],first["execution_id"])
        self.actual().update(status="exited",exit_code=0,log=b"done\n");self.pump()
        self.assertEqual(self.invoke(epoch=2)["state"],"completed")
        self.assertEqual(self.invoke("submit",2)["execution_id"],first["execution_id"])
    def test_absent_after_uncertain_create_is_unknown(self):
        self.submit();self.backend.fault="before-create";self.pump();self.restart();self.pump(3)
        self.assertEqual(self.invoke()["state"],"unknown");self.assertEqual(self.backend.creates,1)
        with self.assertRaises(LeaseLost):self.reg.lifecycle(RID,RUN,2,"destroy",self.identity)
        with self.assertRaises(EngineUnavailable):self.reg.lifecycle("c"*32,"d"*32,1,"create")
    def test_created_after_uncertain_start_not_restarted(self):
        self.submit();self.pump(2);self.backend.fault="before-start";self.pump();self.restart();self.pump(3)
        self.assertEqual(self.invoke()["state"],"unknown");self.assertEqual(self.backend.starts,1)
    def test_cancel_and_timeout_confirm_exit_before_release(self):
        self.start();self.backend.log_fault=True;self.invoke("cancel");self.pump()
        self.assertEqual(self.invoke()["state"],"running");self.assertEqual(self.backend.kills,1)
        self.backend.log_fault=False;self.pump();self.assertEqual(self.invoke()["state"],"canceled")
        oid=RUN+":2:0";self.invoke("submit",oid=oid);self.pump(4);self.now+=11;self.pump(2)
        self.assertEqual(self.invoke(oid=oid)["state"],"timed_out")
        self.reg.lifecycle(RID,RUN,2,"destroy",self.identity);self.assertEqual(len(self.backend.objects),0)
        self.assertEqual(self.reg.resource(RID)["state"],"destroyed")
    def test_pending_cancel_and_conflict_fencing(self):
        self.submit();self.invoke("cancel",2);self.pump(5)
        self.assertEqual(self.invoke(epoch=2)["state"],"canceled");self.assertEqual(self.backend.creates,0)
        with self.assertRaises(LeaseLost):self.invoke("lookup",1)
        with self.assertRaises(ValueError):self.invoke("submit",2,p=payload(source="x=2"))
        self.reg.lifecycle(RID,RUN,2,"destroy",self.identity)
        with self.assertRaises(LeaseLost):self.reg.lifecycle(RID,RUN,3,"create")
    def test_container_identity_mismatch_never_kills(self):
        self.start();self.actual()["labels"]["agent.command.resource"]="wrong";self.invoke("cancel");self.pump()
        self.assertEqual(self.invoke()["state"],"unknown");self.assertEqual(self.backend.kills,0)
    def test_log_prefix_rotation_and_cap(self):
        self.start();self.actual()["log"]=b"abc";self.pump();self.actual()["log"]=b"abcdef";self.pump()
        self.assertEqual(base64.b64decode(self.invoke()["result"]["log_b64"]),b"abcdef")
        self.actual()["log"]=b"new";self.pump();r=self.invoke()["result"]
        self.assertTrue(r["log_truncated"]);self.assertEqual(base64.b64decode(r["log_b64"]),b"abcdef")
    def test_http_role_and_cursor_recovery(self):
        drops={"submit"}
        with command_server(self.root,self.backend,1,CONTROL,WORKER,port=0,after_effect=lambda m,r:m in drops) as server:
            thread=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.02},daemon=True);thread.start()
            try:
                url=f"http://127.0.0.1:{server.server_address[1]}"
                control=CommandRemoteDriver(url,CONTROL,"control",allow_http=True);worker=CommandRemoteDriver(url,WORKER,"worker",control.identity,allow_http=True)
                with self.assertRaises(PermissionError):control.invoke(RID,RUN,self.identity,1,"submit",OID,digest(self.p),self.p)
                with self.assertRaises(TransportUnavailable):worker.invoke(RID,RUN,self.identity,1,"submit",OID,digest(self.p),self.p)
                drops.clear();self.pump(4);self.actual()["log"]=b"first";self.pump()
                a=worker.read_output(RID,RUN,self.identity,2,OID);self.assertEqual(a["data"],b"first")
                self.actual()["log"]=b"first\nsecond";self.pump()
                b=worker.read_output(RID,RUN,self.identity,2,OID,a["next_offset"],a["execution_id"])
                self.assertEqual(b["data"],b"\nsecond");self.assertEqual(self.backend.creates,1)
            finally:server.shutdown();thread.join(5)

    def test_one_inflight_per_resource_and_capacity(self):
        self.submit()
        with self.assertRaises(LeaseLost):self.invoke("submit",oid=RUN+":2:0")
        with self.assertRaises(EngineUnavailable):self.reg.lifecycle("c"*32,"d"*32,1,"create")
        self.invoke("cancel")
        self.invoke("submit",oid=RUN+":2:0")
        self.assertEqual(self.invoke(oid=RUN+":2:0")["state"],"pending")

    def test_output_byte_cap_is_explicit(self):
        self.start();self.actual()["log"]=b"a"*9000;self.pump()
        r=self.invoke()["result"];self.assertTrue(r["log_truncated"])
        self.assertEqual(len(base64.b64decode(r["log_b64"])),8192)
