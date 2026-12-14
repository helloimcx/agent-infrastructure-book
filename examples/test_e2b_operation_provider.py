"""Test the actual fixed supervisor program locally through an injected SDK seam."""
import hashlib
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from e2b_operation_provider import E2BOperationProvider
from remote_agent import COMMAND,E2BRemoteStore,RemoteStore,PARKED,step

class E2BContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.namespace="a"*32
        self.calls=[]
        self.drop=False
        def run(command,timeout):
            argv=shlex.split(command)
            self.assertEqual(argv[:2],["python3","-c"])
            action=argv[4]
            self.calls.append(action)
            # Execute only the checked-in fixed supervisor, not a host shell.
            result=subprocess.run([sys.executable,*argv[1:]],env={**os.environ,"HOME":str(self.root)},
                capture_output=True,text=True,timeout=5)
            if self.drop and action=="start":
                self.drop=False
                raise TimeoutError("injected lost response")
            return SimpleNamespace(stdout=result.stdout,exit_code=result.returncode)
        self.connect=lambda sid:SimpleNamespace(sandbox_id=sid,commands=SimpleNamespace(run=run))
        self.provider=E2BOperationProvider("test-sandbox",self.namespace,self.connect)
        self.provider.initialize()
        self.digest=hashlib.sha256(COMMAND.encode()).hexdigest()
        self.op="b"*32+":probe"

    def test_reopen_and_idempotent_result(self):
        self.provider.check()
        first=self.provider.start(self.op,self.digest)
        another=E2BOperationProvider("test-sandbox",self.namespace,self.connect)
        self.assertEqual(another.lookup(self.op),first)
        self.assertEqual(another.start(self.op,self.digest),first)
        self.assertEqual(first.state,"completed")
        self.assertTrue(first.output.startswith("sandbox-ok:"))
        with self.assertRaises(RuntimeError): another.initialize()

    def test_cancel_before_start_tombstone(self):
        canceled=self.provider.cancel(self.op,self.digest)
        self.assertEqual(canceled.state,"canceled")
        self.assertEqual(self.provider.start(self.op,self.digest),canceled)

    def test_missing_journal_never_recreated(self):
        path=self.root/".agent-book-probe"/(self.namespace+".db")
        path.unlink()
        for action in (self.provider.check,lambda:self.provider.lookup(self.op),
                       lambda:self.provider.start(self.op,self.digest),
                       lambda:self.provider.cancel(self.op,self.digest)):
            with self.assertRaises(RuntimeError): action()
            self.assertFalse(path.exists())

    def test_invalid_inputs_never_execute(self):
        before=len(self.calls)
        with self.assertRaises(ValueError): self.provider.start("bad;command",self.digest)
        with self.assertRaises(ValueError): self.provider.start(self.op,"bad")
        self.assertEqual(len(self.calls),before)

    def test_run_integration_lost_response(self):
        store=E2BRemoteStore(self.root/"runs.db",lambda:100)
        self.addCleanup(store.close)
        rid=store.submit_task("key","this user goal is not a command")[0]
        self.drop=True
        self.assertTrue(step(store,self.provider,"worker"))
        task=store.task(rid)
        self.assertEqual((task["state"],task["operation_state"]),("succeeded","completed"))
        self.assertEqual(self.calls.count("start"),1)
        self.assertIn("lookup",self.calls)
        with self.assertRaises(ValueError): RemoteStore(self.root/"runs.db")

    def test_recovery_after_journal_loss_parks(self):
        now=[100]
        store=E2BRemoteStore(self.root/"runs.db",lambda:now[0])
        self.addCleanup(store.close)
        rid=store.submit_task("key","probe")[0]
        lease=store.claim("old",10)
        op,_,_=store.prepare(lease,self.provider.identity)
        self.provider.start(op[0],op[1])
        (self.root/".agent-book-probe"/(self.namespace+".db")).unlink()
        now[0]=110
        step(store,self.provider,"new")
        self.assertEqual(store.task(rid)["state"],PARKED)
        self.assertEqual(self.calls.count("start"),1)
