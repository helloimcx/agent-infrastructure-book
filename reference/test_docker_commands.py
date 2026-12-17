"""Real Docker Engine integration; run only with explicit trusted local image ID."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from command_contract import manifest
from command_registry import CommandRegistry,TERMINAL
from command_service import CommandRemoteDriver,command_server
from docker_backend import DockerBackend
from test_command_registry import files,CONTROL,WORKER,RID,RUN,OID
from workspace_tools import digest


@unittest.skipUnless(os.getenv("AGENT_COMMAND_IMAGE_ID"),"requires explicit trusted local Docker image ID")
class DockerCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.backend=DockerBackend(os.environ["AGENT_COMMAND_IMAGE_ID"])
        self.reg=CommandRegistry(self.root,self.backend,2,True);self.addCleanup(self.reg.close);self.addCleanup(self.cleanup_containers)
        self.server=command_server(self.root,self.backend,2,CONTROL,WORKER,port=0)
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={"poll_interval":.02},daemon=True);self.thread.start()
        self.addCleanup(self.close_server)
        url=f"http://127.0.0.1:{self.server.server_address[1]}"
        self.control=CommandRemoteDriver(url,CONTROL,"control",allow_http=True)
        self.worker=CommandRemoteDriver(url,WORKER,"worker",self.control.identity,allow_http=True)
        self.identity=self.control.lifecycle(RID,RUN,1,"create")
        self.procs=[];self.addCleanup(self.stop_supervisors)

    def cleanup_containers(self):
        # Only containers from this test's unique registry.
        ids=subprocess.check_output(self.backend.prefix+["ps","-aq","--filter","label=agent.command.provider="+self.reg.identity],env=self.backend.env,text=True).split()
        if ids:subprocess.run(self.backend.prefix+["rm","-f",*ids],env=self.backend.env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)

    def close_server(self):self.server.shutdown();self.server.server_close();self.thread.join(5)
    def supervisor(self):
        env={"PATH":os.environ.get("PATH",os.defpath),"LANG":"C.UTF-8","PYTHONDONTWRITEBYTECODE":"1"}
        p=subprocess.Popen([sys.executable,str(Path(__file__).with_name("command_service.py")),"--role","supervisor","--root",str(self.root),"--image",self.backend.image,"--capacity","2"],env=env)
        self.procs.append(p);return p
    def stop_supervisors(self):
        for p in self.procs:
            if p.poll() is None:p.kill();p.wait(10)
    def submit(self,source,command="python-unittest",timeout=15,oid=OID):
        p=manifest(files({"src/module.py":"def add(a,b): return a+b\n","tests/test_module.py":source}),command,timeout)
        r=self.worker.invoke(RID,RUN,self.identity,1,"submit",oid,digest(p),p)
        return p,r
    def lookup(self,oid=OID,epoch=1):return self.worker.invoke(RID,RUN,self.identity,epoch,"lookup",oid)
    def wait(self,condition,seconds=35):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            x=condition()
            if x:return x
            time.sleep(.12)
        self.fail("condition timed out")
    def terminal(self,oid=OID,epoch=1):
        def check():
            x=self.lookup(oid,epoch)
            if x["state"]=="unknown":self.fail(str(x))
            return x if x["state"] in TERMINAL else None
        return self.wait(check)
    def destroy(self):
        self.control.lifecycle(RID,RUN,2,"destroy",self.identity)
        self.assertEqual(self.reg.resource(RID)["state"],"destroyed")
        self.assertFalse(list((self.root/"inputs").glob("*")))

    def test_actual_unittest_output_and_isolation(self):
        source="""import os, unittest
from pathlib import Path
from src.module import add
class T(unittest.TestCase):
    def test_isolation(self):
        self.assertEqual(os.getuid(),10001)
        self.assertFalse(Path('/var/run/docker.sock').exists())
        self.assertFalse(Path('/spool').exists())
        self.assertFalse(Path('/cas').exists())
        self.assertFalse(any(k.startswith(('AGENT_', 'AWS_', 'PGPASSWORD')) for k in os.environ))
        with self.assertRaises(OSError): Path('/workspace/src/module.py').write_text('bad')
        self.assertEqual(add(2,3),5)
        print('isolated test passed',flush=True)
"""
        _,first=self.submit(source);self.supervisor();r=self.terminal()
        self.assertEqual(r["execution_id"],first["execution_id"]);self.assertEqual(r["result"]["exit_code"],0)
        data=self.worker.read_output(RID,RUN,self.identity,1,OID)
        self.assertIn(b"isolated test passed",data["data"])
        cid=r["result"]["container_id"]
        raw=json.loads(subprocess.check_output(self.backend.prefix+["inspect",cid],env=self.backend.env))[0];h=raw["HostConfig"]
        self.assertEqual(h["NetworkMode"],"none");self.assertTrue(h["ReadonlyRootfs"]);self.assertIn("ALL",h["CapDrop"])
        self.assertGreater(h["Memory"],0);self.assertGreater(h["PidsLimit"],0);self.assertEqual(raw["Config"]["User"],"10001:10001")
        self.assertEqual([(m["Destination"],m["RW"]) for m in raw["Mounts"] if m["Type"]=="bind"],[("/workspace",False)])
        self.assertTrue(all(m["Destination"] in ("/workspace","/tmp") for m in raw["Mounts"]))
        self.destroy();self.assertIsNone(self.backend.inspect(cid))

    def test_real_supervisor_killed_and_output_cursor_resumed(self):
        source="""import time, unittest
class T(unittest.TestCase):
    def test_slow(self):
        print('first-marker',flush=True)
        time.sleep(4)
        print('second-marker',flush=True)
"""
        p,first=self.submit(source,timeout=20);supervisor=self.supervisor()
        def partial():
            x=self.worker.read_output(RID,RUN,self.identity,1,OID)
            return x if b"first-marker" in x["data"] and b"second-marker" not in x["data"] else None
        a=self.wait(partial);cid=self.lookup()["result"]["container_id"]
        supervisor.kill();supervisor.wait(10)
        self.assertEqual(self.backend.inspect(cid)["status"],"running")
        self.supervisor();r=self.terminal(epoch=2)
        b=self.worker.read_output(RID,RUN,self.identity,2,OID,a["next_offset"],a["execution_id"])
        self.assertIn(b"second-marker",b["data"]);self.assertEqual(r["result"]["container_id"],cid)
        self.assertEqual(r["execution_id"],first["execution_id"]);self.assertEqual(r["result"]["exit_code"],0)
        repeated=self.worker.invoke(RID,RUN,self.identity,2,"submit",OID,digest(p),p);self.assertEqual(repeated["execution_id"],first["execution_id"])
        self.destroy()

    def test_actual_deadline_and_cancel_then_cleanup(self):
        source="""import time, unittest
class T(unittest.TestCase):
    def test_slow(self):
        print('started',flush=True)
        time.sleep(20)
"""
        self.submit(source,timeout=2);self.supervisor();r=self.terminal()
        self.assertEqual(r["state"],"timed_out");self.assertEqual(self.backend.inspect(r["result"]["container_id"])["status"],"exited")
        oid=RUN+":2:0";p,_=self.submit(source,timeout=25,oid=oid)
        self.wait(lambda:self.lookup(oid)["state"]=="running")
        self.worker.invoke(RID,RUN,self.identity,1,"cancel",oid,digest(p),p)
        r2=self.terminal(oid);self.assertNotEqual(r["result"]["container_id"],r2["result"]["container_id"]);self.assertEqual(r2["state"],"canceled");self.assertEqual(self.backend.inspect(r2["result"]["container_id"])["status"],"exited")
        self.destroy()

    def test_actual_python_check_does_not_execute_source(self):
        source="raise RuntimeError('must not execute')\n"
        self.submit(source,command="python-check");self.supervisor();r=self.terminal()
        self.assertEqual(r["result"]["exit_code"],0)
        self.assertIn(b"Checked tests/test_module.py",self.worker.read_output(RID,RUN,self.identity,1,OID)["data"])
        self.destroy()

    def test_two_run_resources_use_distinct_containers_and_inputs(self):
        other_rid="c"*32;other_run="d"*32;other_oid=other_run+":1:0"
        ident=self.control.lifecycle(other_rid,other_run,1,"create")
        source="""import unittest, pathlib
class T(unittest.TestCase):
    def test_value(self):
        print(pathlib.Path('/workspace/value.txt').read_text(),flush=True)
"""
        payloads=[manifest(files({"tests/test_module.py":source,"value.txt":v}),"python-unittest") for v in ("first-run-only","second-run-only")]
        self.worker.invoke(RID,RUN,self.identity,1,"submit",OID,digest(payloads[0]),payloads[0])
        self.worker.invoke(other_rid,other_run,ident,1,"submit",other_oid,digest(payloads[1]),payloads[1])
        self.supervisor();a=self.terminal()
        def other_terminal():
            r=self.worker.invoke(other_rid,other_run,ident,1,"lookup",other_oid)
            return r if r["state"] in TERMINAL else None
        b=self.wait(other_terminal)
        self.assertNotEqual(a["result"]["container_id"],b["result"]["container_id"])
        self.assertEqual((a["result"]["exit_code"],b["result"]["exit_code"]),(0,0))
        a_log=self.worker.read_output(RID,RUN,self.identity,1,OID)["data"]
        b_log=self.worker.read_output(other_rid,other_run,ident,1,other_oid)["data"]
        self.assertIn(b"first-run-only",a_log);self.assertNotIn(b"second-run-only",a_log)
        self.assertIn(b"second-run-only",b_log);self.assertNotIn(b"first-run-only",b_log)
        self.control.lifecycle(other_rid,other_run,2,"destroy",ident)
        self.destroy()
