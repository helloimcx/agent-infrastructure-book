"""Local lifecycle/CAS and cross-process failure experiments; no cloud APIs."""
import multiprocessing as mp
import os
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from manifest_cas import ManifestCAS
from manifest_diff import apply_diff, import_report
from project_journal import ProjectJournal
from project_manifest import REPORT, make_manifest
from project_runner import run_project
from sandbox_pool import SandboxPool, LocalProjectDriver, LeaseLost
from test_project_runner import file, payload


class CrashDriver(LocalProjectDriver):
    def __init__(self, root, crash):
        super().__init__(root)
        self.crash = crash

    def ensure(self, rid):
        identity = super().ensure(rid)
        if self.crash == "create":
            os._exit(71)
        return identity

    def destroy(self, rid, identity):
        super().destroy(rid, identity)
        if self.crash == "destroy":
            os._exit(72)


def worker_crash(root, action):
    root = Path(root)
    with closing(SandboxPool(root/"pool.sqlite", CrashDriver(root/"slots", action), ManifestCAS(root/"cas"), 1)) as pool:
        pool.reconcile()


def worker_submit_then_exit(root, lease, ref):
    root = Path(root)
    with closing(SandboxPool(root/"pool.sqlite", LocalProjectDriver(root/"slots"), ManifestCAS(root/"cas"), 1, lambda:100)) as pool:
        pool.submit(lease,"lost-ack",ref)
        os._exit(73)


def worker_acquire(root, name, barrier, queue):
    root = Path(root)
    with closing(SandboxPool(root/"pool.sqlite", LocalProjectDriver(root/"slots"), ManifestCAS(root/"cas"), 1)) as pool:
        barrier.wait(timeout=10)
        lease = pool.acquire(name, "run")
        queue.put((name, lease.resource_id if lease else None))


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cas = ManifestCAS(self.root/"cas")
        self.driver = LocalProjectDriver(self.root/"slots")
        self.now = 100
        self.pool = SandboxPool(self.root/"pool.sqlite", self.driver, self.cas, 1, lambda:self.now)

    def tearDown(self):
        self.pool.close()
        self.temp.cleanup()

    def warm(self):
        self.assertEqual(self.pool.reconcile(), [])
        return self.pool.acquire("tenant-a", "run-a", 10)

    def test_cas_dedup_version_scope_and_corruption(self):
        p = payload(); ref = self.cas.put("tenant-a", p)
        self.assertEqual(self.cas.put("tenant-a", p), ref)
        self.assertEqual(self.cas.get("tenant-a", ref), p)
        with self.assertRaises(FileNotFoundError): self.cas.get("tenant-b", ref)
        q = make_manifest([{**p["files"][0], "version":2}, p["files"][1]])
        self.assertNotEqual(self.cas.put("tenant-a", q), ref)
        self.assertEqual(len(list((self.root/"cas/tenant-a/blobs").iterdir())), 1)
        self.assertEqual(len(list((self.root/"cas/tenant-a/manifests").iterdir())), 2)
        blob = next((self.root/"cas/tenant-a/blobs").iterdir()); blob.write_text("altered")
        with self.assertRaises(ValueError): self.cas.get("tenant-a", ref)
        with self.assertRaises(ValueError): self.cas.put("tenant-a", p)

    def test_real_execution_and_diff_import(self):
        lease = self.warm()
        p = payload(False); ref = self.pool.publish_head(lease,None,p)
        accepted = self.pool.submit_head(lease,"op1",ref)
        self.assertEqual(self.pool.submit_head(lease,"op1",ref),accepted)
        failed = self.pool.execute_one(lease)
        self.assertEqual(failed["result"]["status"],"failed")
        self.assertEqual(failed["result"]["manifest_id"],p["manifest_id"])
        first_ref = self.pool.import_execution_report(lease,"op1",ref)
        self.assertEqual(self.pool.import_execution_report(lease,"op1",ref),first_ref)
        first = self.cas.get(lease.tenant,first_ref)
        q = make_manifest(sorted([*([f for f in first["files"] if f["path"] != payload()["files"][1]["path"]]),
                                  {**payload()["files"][1],"version":2}],key=lambda f:f["path"]))
        ref2 = self.pool.publish_head(lease,first_ref,q)
        with self.assertRaises(ValueError): self.pool.submit_head(lease,"stale",first_ref)
        self.pool.submit_head(lease,"op2",ref2)
        passed = self.pool.execute_one(lease)
        self.assertEqual(passed["result"]["status"],"passed")
        self.assertIn("4/4 passed", passed["result"]["log"])
        after_ref = self.pool.import_execution_report(lease,"op2",ref2)
        after = self.cas.get(lease.tenant,after_ref)
        self.assertEqual(self.pool.head(lease),after_ref)
        self.assertEqual(self.pool.import_execution_report(lease,"op1",ref),first_ref)
        self.assertEqual(self.pool.head(lease),after_ref)
        report = next(f for f in after["files"] if f["path"]==REPORT)
        self.assertEqual(report["version"],2)
        self.assertEqual(self.cas.get(lease.tenant,self.cas.put(lease.tenant,after)),after)
        self.assertEqual(self.pool.lookup(lease,"op2"),passed)
        self.assertIsNone(self.pool.execute_one(lease))

    def test_head_conflict_and_import_transaction_rollback(self):
        a=self.warm();p=payload();ref=self.pool.publish_head(a,None,p)
        self.pool.submit_head(a,"op",ref);self.pool.execute_one(a)
        newer=make_manifest([{**p["files"][0],"version":2},p["files"][1]])
        newref=self.pool.publish_head(a,ref,newer)
        with self.assertRaises(ValueError): self.pool.import_execution_report(a,"op",ref)
        self.assertEqual(self.pool.head(a),newref)
        with self.assertRaises(ValueError): self.pool.publish_head(a,newref,p)
        self.pool.submit_head(a,"op2",newref);self.pool.execute_one(a)
        self.pool.db.execute("CREATE TRIGGER injected BEFORE INSERT ON report_imports BEGIN SELECT RAISE(ABORT, 'injected'); END")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError): self.pool.import_execution_report(a,"op2",newref)
        self.assertEqual(self.pool.head(a),newref)
        self.pool.db.execute("DROP TRIGGER injected")
        imported=self.pool.import_execution_report(a,"op2",newref)
        self.assertEqual(self.pool.head(a),imported)
        self.assertEqual(self.pool.import_execution_report(a,"op2",newref),imported)

    def test_diff_stale_duplicate_unauthorized_and_atomic(self):
        p=payload(); result=run_project(p); current=import_report(p,p,result)
        with self.assertRaises(ValueError): import_report(p,current,result)
        old=p["files"][0]; change={"path":old["path"],"expected_version":1,"expected_sha256":old["sha256"],
            "content":old["content"],"sha256":old["sha256"]}
        for changes,allowed in (([change],{REPORT}),([change,change],{old["path"]}),
            ([{**change,"expected_sha256":"wrong"}],{old["path"]})):
            with self.assertRaises(ValueError): apply_diff(p,p,changes,allowed)
        self.assertEqual(p,payload())

    def test_lease_renew_expiry_tombstone_and_new_identity(self):
        a=self.warm(); self.assertEqual(self.pool.acquire(a.tenant,a.request_id),a)
        self.assertIsNone(self.pool.acquire("tenant-b","other"))
        self.now=105; self.pool.renew(a,10)
        self.now=111; self.assertIsNone(self.pool.lookup(a,"unknown"))
        self.now=115
        with self.assertRaises(LeaseLost): self.pool.lookup(a,"unknown")
        with self.assertRaises(LeaseLost): self.pool.acquire(a.tenant,a.request_id)
        old_identity=self.pool.states()[0]["identity"]
        self.assertEqual(self.pool.reconcile(),[])
        self.assertEqual(self.pool.states()[0]["state"],"destroyed")
        self.assertEqual(self.pool.reconcile(),[])
        b=self.pool.acquire("tenant-b","other")
        self.assertNotEqual(a.resource_id,b.resource_id)
        self.assertNotEqual(old_identity,self.pool.states()[-1]["identity"])
        self.assertIsNone(self.pool.lookup(b,"unknown"))
        with self.assertRaises(LeaseLost): self.pool.renew(a)

    def test_fencing_and_release(self):
        a=self.warm()
        for wrong in (replace(a,tenant="tenant-b"),replace(a,epoch=2),replace(a,request_id="wrong")):
            with self.assertRaises(LeaseLost): self.pool.lookup(wrong,"op")
            with self.assertRaises(LeaseLost): self.pool.release(wrong)
        self.pool.release(a);self.pool.release(a)
        with self.assertRaises(LeaseLost): self.pool.lookup(a,"op")
        self.assertEqual(self.pool.reconcile(),[])
        self.pool.release(a)
        with self.assertRaises(LeaseLost): self.pool.acquire(a.tenant,a.request_id)

    def test_identity_replacement_never_released_to_pool(self):
        a=self.warm(); original=self.pool.states()[0]["identity"]
        self.driver.destroy(a.resource_id,original)
        replacement=self.driver.ensure(a.resource_id)
        self.assertNotEqual(original,replacement)
        with self.assertRaises(LeaseLost): self.pool.lookup(a,"op")
        self.pool.release(a)
        self.assertEqual(len(self.pool.reconcile()),1)
        self.assertEqual(self.pool.states()[0]["state"],"draining")
        self.assertEqual(self.driver.inspect(a.resource_id),replacement)
        self.assertIsNone(self.pool.acquire("tenant-b","other"))

    def test_unknown_running_never_replayed(self):
        a=self.warm(); ref=self.cas.put(a.tenant,payload())
        before=self.pool.submit(a,"op",ref)
        with closing(ProjectJournal(self.root/"slots"/a.resource_id)) as journal: journal.claim()
        self.assertIsNone(self.pool.execute_one(a))
        unknown=self.pool.lookup(a,"op")
        self.assertEqual(unknown["state"],"unknown")
        self.assertEqual(unknown["execution_id"],before["execution_id"])
        self.assertEqual(self.pool.submit(a,"op",ref),unknown)

    def test_process_death_after_create_before_ack(self):
        ctx=mp.get_context("spawn"); process=ctx.Process(target=worker_crash,args=(str(self.root),"create"))
        process.start();process.join(15)
        self.assertEqual(process.exitcode,71)
        row=self.pool.states()[0];self.assertEqual(row["state"],"provisioning")
        identity=self.driver.inspect(row["resource_id"])
        self.assertEqual(self.pool.reconcile(),[])
        new=self.pool.states()[0]
        self.assertEqual((new["resource_id"],new["identity"],new["state"]),(row["resource_id"],identity,"ready"))

    def test_process_death_after_destroy_before_ack(self):
        a=self.warm();self.pool.release(a)
        ctx=mp.get_context("spawn"); process=ctx.Process(target=worker_crash,args=(str(self.root),"destroy"))
        process.start();process.join(15)
        self.assertEqual(process.exitcode,72)
        self.assertEqual(self.pool.states()[0]["state"],"draining")
        self.assertIsNone(self.driver.inspect(a.resource_id))
        self.assertEqual(self.pool.reconcile(),[])
        self.assertEqual(self.pool.states()[0]["state"],"destroyed")

    def test_two_processes_compete_for_one_slot(self):
        self.pool.reconcile()
        ctx=mp.get_context("spawn");barrier=ctx.Barrier(2);queue=ctx.Queue()
        processes=[ctx.Process(target=worker_acquire,args=(str(self.root),name,barrier,queue)) for name in ("a","b")]
        for p in processes: p.start()
        results=[queue.get(timeout=15) for _ in processes]
        for p in processes: p.join(15);self.assertEqual(p.exitcode,0)
        self.assertEqual(sum(rid is not None for _,rid in results),1)
        self.assertEqual(len([row for row in self.pool.states() if row["state"]=="leased"]),1)

    def test_submit_ack_loss_and_same_journal_recovery(self):
        a=self.warm();ref=self.cas.put(a.tenant,payload())
        ctx=mp.get_context("spawn");p=ctx.Process(target=worker_submit_then_exit,args=(str(self.root),a,ref))
        p.start();p.join(15);self.assertEqual(p.exitcode,73)
        pending=self.pool.lookup(a,"lost-ack")
        self.assertEqual(pending["state"],"pending")
        self.assertEqual(self.pool.submit(a,"lost-ack",ref),pending)
        result=self.pool.execute_one(a)
        self.assertEqual(result["execution_id"],pending["execution_id"])
        self.assertEqual(result["result"]["status"],"passed")
        self.assertIsNone(self.pool.execute_one(a))

    def test_reconcile_retired_directory_and_canceled_operation(self):
        a=self.warm();ref=self.cas.put(a.tenant,payload())
        canceled=self.pool.cancel(a,"never",ref)
        self.assertEqual(self.pool.submit(a,"never",ref),canceled)
        self.assertIsNone(self.pool.execute_one(a))
        self.pool.release(a)
        path=self.root/"slots"/a.resource_id;retired=path.with_name(path.name+".retired")
        path.rename(retired)
        self.assertEqual(self.pool.reconcile(),[])
        self.assertFalse(retired.exists())
        self.assertEqual(self.pool.states()[0]["state"],"destroyed")

    def test_expiry_during_action_does_not_return_authorized_receipt(self):
        a=self.warm();ref=self.cas.put(a.tenant,payload())
        real=self.driver.invoke
        def invoke(*args):
            result=real(*args);self.now=111;return result
        self.driver.invoke=invoke
        with self.assertRaises(LeaseLost): self.pool.submit(a,"op",ref)
        with closing(ProjectJournal(self.root/"slots"/a.resource_id)) as journal:
            self.assertEqual(journal.lookup("op")["state"],"pending")
        with self.assertRaises(LeaseLost): self.pool.lookup(a,"op")
        self.assertEqual(self.pool.reconcile(),[])

    def test_pool_binding_cannot_change(self):
        with self.assertRaises(ValueError): SandboxPool(self.root/"pool.sqlite", self.driver,self.cas,2)
        with self.assertRaises(ValueError): SandboxPool(self.root/"pool.sqlite", LocalProjectDriver(self.root/"other"),self.cas,1)
