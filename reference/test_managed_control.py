"""Real PostgreSQL multi-connection claims and process-death integration tests."""
import json
import multiprocessing as mp
import os
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from psycopg import sql
from pg_store import open_db
from persistent_runtime import LostLease
from managed_driver import DriverRegistry
from managed_control import ControlStore,reserve,reconcile_one
from managed_project import ManagedProjectStore,ManagedProfile,ManagedProvider,initialize_managed
from manifest_cas import ManifestCAS
from project_worker import ProjectScriptedModel,step
from project_store import TEST_TOOL
from project_manifest import REPORT
from workspace_tools import digest
from test_project_runner import payload


def crash_reconciler(dsn,schema,root,identity):
    with closing(DriverRegistry(root)) as driver,closing(ControlStore(dsn,schema,identity)) as control:
        reconcile_one(control,driver,"crashed",after_effect=lambda:os._exit(91))


class ManagedTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"];self.schema="managed_test_"+uuid.uuid4().hex
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.driver=DriverRegistry(self.root/"spool",True);self.addCleanup(self.driver.close)
        self.profile=ManagedProfile(provider_ref="managed-project:"+self.driver.identity)
        initialize_managed(self.dsn,self.profile,2,self.schema);self.addCleanup(self.drop)
        self.store=ManagedProjectStore(self.dsn,self.profile,self.schema);self.addCleanup(self.store.close)
        self.control=ControlStore(self.dsn,self.schema,self.driver.identity);self.addCleanup(self.control.close)
        self.provider=ManagedProvider(self.control,self.driver,ManifestCAS(self.root/"cas"));self.model=ProjectScriptedModel()
        self.rid=self.store.submit_task("key","repair project")[0]

    def drop(self):
        with closing(open_db(self.dsn,"public")) as db: db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def due(self):
        self.store.db.execute("UPDATE checkpoints SET available_at=clock_timestamp()")
        self.store.db.execute("UPDATE harness_operations SET available_at=clock_timestamp()")
        self.store.db.execute("UPDATE sandbox_resources SET available_at=clock_timestamp()")

    def expire_intents(self): self.store.db.execute("UPDATE sandbox_resources SET claim_expiry=clock_timestamp()-interval '1 sec' WHERE claim_worker IS NOT NULL")
    def reserve(self,rid=None):
        with self.store.db.transaction():
            rid=rid or self.rid
            self.store.db.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE",(rid,))
            return reserve(self.store.db,rid)
    def drive(self,worker="a",**kw): return step(self.store,self.model,self.provider,worker,**kw)
    def task(self): return self.store.task(self.rid)
    def until_waiting(self):
        for _ in range(12):
            self.due();self.drive()
            task=self.task()
            if task["sandbox"]: return task
        self.fail("no sandbox intent")
    def finish(self):
        for i in range(70):
            self.due();reconcile_one(self.control,self.driver,"control-"+str(i%2));self.driver.pump()
            task=self.task()
            if task["state"] in ("succeeded","failed","canceled","needs_reconciliation"): return task
            self.drive("worker-"+str(i%2))
        self.fail("run not terminal")
    def crash(self):
        ctx=mp.get_context("spawn");p=ctx.Process(target=crash_reconciler,args=(self.dsn,self.schema,str(self.root/"spool"),self.driver.identity))
        p.start();p.join(20)
        if p.is_alive(): p.kill();p.join();self.fail("reconciler stuck")
        self.assertEqual(p.exitcode,91)

    def test_full_harness_repair_and_terminal_destroy(self):
        task=self.until_waiting();self.assertEqual(task["sandbox"]["state"],"provisioning")
        self.assertEqual(task["operations"][-1]["state"],"planned")
        rid=task["sandbox"]["resource_id"]
        task=self.finish();self.assertEqual(task["state"],"succeeded",task)
        reports=self.store.db.execute("SELECT version,content FROM workspace_revisions WHERE run_id=%s AND path=%s ORDER BY version",(self.rid,REPORT)).fetchall()
        self.assertEqual([(v,json.loads(c)["status"]) for v,c in reports],[(1,"failed"),(2,"passed")])
        self.assertEqual(task["sandbox"]["resource_id"],rid)
        if self.task()["sandbox"]["state"]!="destroyed":
            self.assertTrue(reconcile_one(self.control,self.driver,"cleanup"))
        self.assertEqual(self.task()["sandbox"]["state"],"destroyed")
        self.assertIsNone(self.driver.driver.inspect(rid))
        self.assertEqual(self.driver.row(rid)["state"],"destroyed")

    def test_create_process_death_and_stale_ack(self):
        rid,_,_=self.reserve();self.crash()
        self.assertEqual(self.task()["sandbox"]["state"],"provisioning")
        identity=self.driver.driver.inspect(rid);self.assertTrue(identity)
        self.expire_intents();self.assertTrue(reconcile_one(self.control,self.driver,"takeover"))
        self.assertEqual(self.task()["sandbox"]["identity"],identity)
        self.assertEqual(self.task()["sandbox"]["claim_epoch"],2)
        self.assertEqual(len(list((self.root/"spool/resources").iterdir())),1)

    def test_destroy_process_death_and_tombstone(self):
        rid,_,_=self.reserve();reconcile_one(self.control,self.driver,"a")
        self.store.cancel(self.rid);self.assertEqual(self.task()["state"],"canceled")
        self.crash();self.assertEqual(self.task()["sandbox"]["state"],"draining")
        self.assertIsNone(self.driver.driver.inspect(rid));self.expire_intents()
        self.assertTrue(reconcile_one(self.control,self.driver,"b"))
        self.assertEqual(self.task()["sandbox"]["state"],"destroyed")
        self.assertEqual(self.reserve()[0],rid)

    def test_two_reconcilers_claim_independent_intents_and_fence(self):
        self.reserve();r2=self.store.submit_task("key2","two")[0];self.reserve(r2)
        barrier=threading.Barrier(2);results=[];errors=[]
        def claim(name):
            try:
                with closing(ControlStore(self.dsn,self.schema,self.driver.identity)) as control:
                    barrier.wait(timeout=5);results.append(control.claim(name))
            except Exception as exc: errors.append(exc)
        threads=[threading.Thread(target=claim,args=(str(i),)) for i in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(15)
        self.assertEqual(errors,[]);self.assertEqual(len(results),2)
        self.assertNotEqual(results[0].resource_id,results[1].resource_id)
        self.assertIsNone(self.control.claim("third"))
        stale=results[0];identity=self.driver.lifecycle(stale.resource_id,stale.run_id,stale.epoch,"create")
        self.expire_intents()
        with self.assertRaises(LostLease): self.control.confirm(stale,identity)
        for _ in range(2): self.assertTrue(reconcile_one(self.control,self.driver,"retry"))
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM sandbox_resources WHERE state='ready'").fetchone()[0],2)

    def test_capacity_counts_unknown_and_parked_resources(self):
        self.reserve();r2=self.store.submit_task("key2","two")[0];self.reserve(r2)
        r3=self.store.submit_task("key3","three")[0];self.assertIsNone(self.reserve(r3))
        reconcile_one(self.control,self.driver,"a");reconcile_one(self.control,self.driver,"b")
        self.store.db.execute("UPDATE runs SET state='needs_reconciliation' WHERE id=%s",(self.rid,))
        self.assertIsNone(self.control.claim("cleanup"));self.assertIsNone(self.reserve(r3))
        self.store.cancel(r2);self.assertTrue(reconcile_one(self.control,self.driver,"cleanup"))
        self.assertIsNotNone(self.reserve(r3))
        self.assertEqual(self.task()["sandbox"]["state"],"ready")

    def test_run_lease_authorization_and_provider_fencing(self):
        rid,_,_=self.reserve();reconcile_one(self.control,self.driver,"create")
        a=self.store.claim("a",90);scoped=self.provider.for_lease(a);p=payload();oid=self.rid+":test"
        receipt=scoped.submit(oid,digest(p),p)
        self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 sec' WHERE id=%s",(self.rid,))
        b=self.store.claim("b",90);self.assertGreater(b.epoch,a.epoch)
        with self.assertRaises(LostLease): scoped.lookup(oid)
        self.assertEqual(self.provider.for_lease(b).lookup(oid),receipt)
        from sandbox_pool import LeaseLost
        with self.assertRaises(LeaseLost): self.driver.invoke(rid,self.rid,self.task()["sandbox"]["identity"],a.epoch,"lookup",oid)
        self.assertEqual(self.driver.pump(),1)
        self.assertEqual(self.provider.for_lease(b).lookup(oid)["result"]["status"],"passed")

    def test_cancel_before_resource_ready_no_execution(self):
        task=self.until_waiting();rid=task["sandbox"]["resource_id"]
        self.store.cancel(self.rid)
        final=self.finish();self.assertEqual(final["state"],"canceled",final)
        for _ in range(3): reconcile_one(self.control,self.driver,"cleanup")
        self.assertEqual(self.task()["sandbox"]["state"],"destroyed")
        self.assertIsNone(self.driver.driver.inspect(rid))
