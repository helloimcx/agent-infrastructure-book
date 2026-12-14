"""Process-level recovery tests on a local SQLite file; no paid provider calls."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from agent_server import AgentStore

HERE = Path(__file__).resolve().parent

# The child persists a lease and an event, then waits without a shutdown hook.
HOLD = """
import sys,time
from pathlib import Path
from agent_server import AgentStore
store=AgentStore(sys.argv[1],lambda:100)
lease=store.claim("old-process",10)
assert lease is not None
store.append(lease,"before_crash")
Path(sys.argv[2]).write_text("ready")
if sys.argv[3]=="hold":
    time.sleep(60)
else:
    sys.stdin.readline()
    from persistent_runtime import LostLease
    try:
        store.finish_task(lease,"stale")
    except LostLease:
        print("fenced")
    else:
        raise AssertionError("stale owner committed")
"""
TAKEOVER = """
import sys
from agent_server import run_once
assert run_once(sys.argv[1],"replacement",clock=lambda:110)
"""

class WorkerProcessRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.path=self.root/"runtime.db"
        self.ready=self.root/"ready"
        self.store=AgentStore(self.path,lambda:100)
        self.addCleanup(self.store.close)
        self.run_id=self.store.submit_task("request","one two three")[0]

    def start_old(self,mode):
        process=subprocess.Popen([sys.executable,"-c",HOLD,str(self.path),str(self.ready),mode],
            cwd=HERE,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.addCleanup(self.cleanup_child,process)
        deadline=time.monotonic()+10
        while not self.ready.exists():
            if process.poll() is not None:
                self.fail("child exited before committing lease: "+process.communicate()[1])
            if time.monotonic()>=deadline:
                self.fail("child did not commit lease")
            time.sleep(.02)
        return process

    @staticmethod
    def cleanup_child(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def takeover(self):
        subprocess.run([sys.executable,"-c",TAKEOVER,str(self.path)],
            cwd=HERE,check=True,timeout=10,capture_output=True,text=True)
        task=self.store.task(self.run_id)
        self.assertEqual((task["state"],task["epoch"],task["result"]),("succeeded",2,"words=3"))
        events=self.store.events(self.run_id)
        self.assertEqual([e[0] for e in events],list(range(1,len(events)+1)))
        self.assertEqual([e[1] for e in events],
            ["queued","claimed","before_crash","claimed","analysis_started","succeeded"])

    def test_forced_process_exit_and_replacement(self):
        child=self.start_old("hold")
        child.kill()
        child.communicate(timeout=5)
        self.assertNotEqual(child.returncode,0)
        self.takeover()

    def test_live_old_process_is_fenced_after_takeover(self):
        child=self.start_old("wait")
        self.takeover()
        stdout,stderr=child.communicate(input="resume\n",timeout=5)
        self.assertEqual(child.returncode,0,stderr)
        self.assertIn("fenced",stdout)
        self.assertEqual(self.store.task(self.run_id)["result"],"words=3")

    def test_worker_cli_claims_existing_task(self):
        # Use a new database created with the real clock to test the actual CLI.
        path=self.root/"cli.db"
        store=AgentStore(path)
        self.addCleanup(store.close)
        run_id=store.submit_task("cli","one two")[0]
        env=dict(os.environ)
        for key in ("AGENT_DEMO_TOKEN","AGENT_MODEL_API_KEY","AGENT_MODEL_BASE_URL","AGENT_MODEL_NAME"):
            env.pop(key,None)
        worker=subprocess.Popen([sys.executable,str(HERE/"agent_worker.py"),"--db",str(path)],
            cwd=HERE,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.addCleanup(self.cleanup_child,worker)
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            if worker.poll() is not None:
                self.fail("worker exited: "+worker.communicate()[1])
            task=store.task(run_id)
            if task["state"]=="succeeded":
                self.assertEqual(task["result"],"words=2")
                return
            time.sleep(.05)
        self.fail("worker did not finish the persisted task")
