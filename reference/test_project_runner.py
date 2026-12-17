"""Pure contract, actual subprocess and SDK-shaped transport tests (no cloud calls)."""
import base64
import copy
import json
import shlex
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from project_manifest import (SOURCE_A,SOURCE_B,REPORT,make_manifest,validate_manifest,materialize,
                              content_digest,validate_result)
from project_journal import ProjectJournal
from project_runner import run_project
from project_provider import E2BProjectProvider
from project_rpc import handle
from workspace_tools import digest


def file(path,content,version=1):
    return {"path":path,"version":version,"sha256":content_digest(content),"content":content}


def payload(fixed=True):
    return make_manifest([file(SOURCE_B,"def add(a,b): return a+b\n"),
                          file(SOURCE_A,"def add(a,b): return a+b\n" if fixed else "def add(a,b): return a-b\n")])


class ProjectRunnerTests(unittest.TestCase):
    def test_manifest_canonical_and_version_bound(self):
        p=payload()
        self.assertEqual(len(validate_manifest(p)),2)
        q=payload(); q["files"][0]["version"]=2
        with self.assertRaises(ValueError): validate_manifest(q)
        self.assertNotEqual(make_manifest(q["files"])["manifest_id"],p["manifest_id"])
        q=payload(); q["files"][0]["content"]="different"
        with self.assertRaises(ValueError): validate_manifest(q)

    def test_bad_paths_duplicate_and_prefix_collision(self):
        for name in ("../escape","/abs","src","src/adjustment.py","src/adjustment.py/nested"):
            p=payload()
            files=sorted(p["files"]+[file(name,"x")],key=lambda f:f["path"])
            with self.subTest(name=name),self.assertRaises(ValueError): make_manifest(files)

    def test_materialization_exact_bytes_and_fresh_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            p=payload(False);materialize(p,root)
            for f in p["files"]:
                self.assertEqual((root/f["path"]).read_bytes(),f["content"].encode())
            with self.assertRaises(ValueError): materialize(p,root)

    def test_real_multi_file_and_report(self):
        broken=run_project(payload(False)); fixed=run_project(payload())
        self.assertEqual((broken["status"],fixed["status"]),("failed","passed"))
        self.assertIn("1/4 passed",broken["log"])
        self.assertIn("4/4 passed",fixed["log"])
        self.assertEqual(fixed["artifact"]["path"],REPORT)
        self.assertEqual(json.loads(fixed["artifact"]["content"])["manifest_id"],payload()["manifest_id"])
        self.assertEqual(fixed["artifact"]["sha256"],content_digest(fixed["artifact"]["content"]))

    def test_artifact_and_result_tampering(self):
        p=payload(); result=run_project(p)
        for field,value in (("path","src/calculator.py"),("sha256","x"),("content","forged")):
            q=copy.deepcopy(result);q["artifact"][field]=value
            with self.assertRaises(ValueError): validate_result(p,q)
        q=copy.deepcopy(result);q["manifest_id"]="0"*64
        with self.assertRaises(ValueError): validate_result(p,q)

    def test_journal_recovery_does_not_replay(self):
        with tempfile.TemporaryDirectory() as directory,closing(ProjectJournal(directory,True)) as j:
            p=payload(); original=j.submit("op",digest(p),p)
            self.assertEqual(j.submit("op",digest(p),p),original)
            j.claim();j.recover_running()
            self.assertEqual(j.lookup("op")["state"],"unknown")
            self.assertIsNone(j.claim())
            self.assertEqual(j.cancel("never",digest(p),p)["state"],"canceled")
            self.assertEqual(j.submit("never",digest(p),p)["state"],"canceled")

    def test_e2b_fixed_rpc_interop_and_identity(self):
        with tempfile.TemporaryDirectory() as directory,closing(ProjectJournal(directory,True)) as j:
            requests=[]
            class Commands:
                def run(self,command,timeout):
                    argv=shlex.split(command)
                    self_outer.assertEqual(argv[:5],["python3","/opt/agent-book/project_rpc.py","--directory",
                        "/var/lib/agent-book-project","--request"])
                    self_outer.assertEqual(len(argv),6)
                    req=json.loads(base64.b64decode(argv[-1]));requests.append(req)
                    return SimpleNamespace(exit_code=0,stdout=json.dumps(handle(j,req)))
            self_outer=self
            provider=E2BProjectProvider("sandbox-test",j.identity,connect=lambda _:SimpleNamespace(
                sandbox_id="sandbox-test",commands=Commands()))
            provider.check();p=payload()
            self.assertIsNone(provider.lookup("op"))
            self.assertEqual(provider.submit("op",digest(p),p)["state"],"pending")
            self.assertEqual(provider.submit("op",digest(p),p)["execution_id"],j.lookup("op")["execution_id"])
            self.assertEqual(provider.cancel("op",digest(p),p)["state"],"canceled")
            self.assertEqual(requests[2]["payload"],p)
            with self.assertRaises(ValueError): handle(j,{"journal_id":"0"*32,"action":"check"})
            with self.assertRaises(ValueError):
                E2BProjectProvider("sandbox-test",j.identity,connect=lambda _:SimpleNamespace(sandbox_id="wrong")).check()
