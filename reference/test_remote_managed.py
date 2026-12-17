"""Real PostgreSQL + network provider integration, reconnect and bounded deferral."""
import json
import os
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from psycopg import sql
from pg_store import open_db
from managed_driver import DriverRegistry
from managed_control import ControlStore,reconcile_one
from managed_project import ManagedProvider
from remote_managed_project import RemoteManagedProfile,RemoteProjectStore,initialize_remote,MAX_TRANSPORT_DEFERRALS
from test_remote_sandbox import RunningServer
from manifest_cas import ManifestCAS
from project_worker import ProjectScriptedModel,step
from project_manifest import REPORT
from project_journal import ProjectJournal
from project_store import TEST_TOOL

class RemoteManagedTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"];self.schema="remote_test_"+uuid.uuid4().hex
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.driver=DriverRegistry(self.root/"provider",True);self.addCleanup(self.driver.close)
        self.drop_methods=set();self.server=RunningServer(self.root/"provider",self.drop);self.addCleanup(self.close_server)
        self.control_client=self.server.client("control",self.driver.identity);self.worker_client=self.server.client("worker",self.driver.identity)
        self.profile=RemoteManagedProfile(provider_ref="managed-project:"+self.driver.identity)
        initialize_remote(self.dsn,self.profile,2,self.schema);self.addCleanup(self.drop_schema)
        self.store=RemoteProjectStore(self.dsn,self.profile,self.schema);self.addCleanup(self.store.close)
        self.control=ControlStore(self.dsn,self.schema,self.driver.identity);self.addCleanup(self.control.close)
        self.provider=ManagedProvider(self.control,self.worker_client,ManifestCAS(self.root/"runtime-cas"));self.model=ProjectScriptedModel()
        self.rid=self.store.submit_task("key","repair two-module project through network")[0]

    def drop(self,method,result): return method in self.drop_methods
    def close_server(self):
        if self.server: self.server.close();self.server=None
    def drop_schema(self):
        with closing(open_db(self.dsn,"public")) as db: db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
    def due(self):
        self.store.db.execute("UPDATE checkpoints SET available_at=clock_timestamp()")
        self.store.db.execute("UPDATE harness_operations SET available_at=clock_timestamp()")
        self.store.db.execute("UPDATE sandbox_resources SET available_at=clock_timestamp()")
    def task(self): return self.store.task(self.rid)
    def operation(self): return [o for o in self.task()["operations"] if o["tool_name"]==TEST_TOOL][-1]
    def drive(self,worker="runtime"):
        self.due();return step(self.store,self.model,self.provider,worker)
    def reconcile(self,worker="control"):
        self.due();return reconcile_one(self.control,self.control_client,worker)
    def until_waiting(self):
        for _ in range(12):
            self.drive()
            task=self.task()
            if task["sandbox"]:
                self.assertEqual(task["sandbox"]["state"],"provisioning");self.assertEqual(self.operation()["state"],"planned");return task
        self.fail("resource not reserved")
    def journal(self): return ProjectJournal(self.root/"provider/resources"/self.task()["sandbox"]["resource_id"])
    def finish(self):
        for i in range(70):
            self.reconcile("control"+str(i%2));self.driver.pump();task=self.task()
            if task["state"] in ("succeeded","failed","canceled","needs_reconciliation"): return task
            self.drive("worker"+str(i%2))
        self.fail("Run not terminal")
    def provision(self): self.until_waiting();self.assertTrue(self.reconcile());self.assertEqual(self.task()["sandbox"]["state"],"ready")
    def reports(self): return [(v,json.loads(content)["status"]) for v,content in self.store.db.execute("SELECT version,content FROM workspace_revisions WHERE run_id=%s AND path=%s ORDER BY version",(self.rid,REPORT)).fetchall()]

    def test_full_harness_with_remote_provider(self):
        self.provision();final=self.finish();self.assertEqual(final["state"],"succeeded",final)
        self.assertEqual(self.reports(),[(1,"failed"),(2,"passed")])
        self.reconcile();self.assertEqual(self.task()["sandbox"]["state"],"destroyed")

    def test_lifecycle_ack_loss_reconciles_same_resource(self):
        task=self.until_waiting();rid=task["sandbox"]["resource_id"]
        self.drop_methods.add("lifecycle");self.reconcile()
        self.assertEqual(self.task()["sandbox"]["state"],"provisioning");j=self.driver.row(rid)["identity"]
        self.drop_methods.clear();self.reconcile("replacement")
        self.assertEqual(self.task()["sandbox"]["identity"],j)
        self.store.cancel(self.rid);self.drop_methods.add("lifecycle");self.reconcile()
        self.assertEqual(self.task()["sandbox"]["state"],"draining");self.assertEqual(self.driver.row(rid)["state"],"destroyed")
        self.drop_methods.clear();self.reconcile("replacement2")
        self.assertEqual(self.task()["sandbox"]["state"],"destroyed")

    def test_disconnect_then_restart_and_takeover_without_resubmit(self):
        self.provision();self.drop_methods.update(("submit","lookup"));self.drive("first")
        op=self.operation();self.assertEqual((op["state"],op["transport_deferrals"]),("dispatching",1))
        with closing(self.journal()) as journal: receipt=journal.lookup(op["operation_id"])
        self.assertEqual(receipt["state"],"pending")
        port=self.server.port;self.close_server();self.drive("replacement");self.assertEqual(self.operation()["transport_deferrals"],2)
        self.drop_methods.clear();self.server=RunningServer(self.root/"provider",self.drop,port)
        self.driver.pump();self.drive("replacement2")
        self.assertEqual(self.operation()["execution_id"],receipt["execution_id"])
        with closing(self.journal()) as journal: self.assertEqual(journal.db.execute("SELECT count(*) FROM jobs").fetchone()[0],1)
        self.assertEqual(self.reports(),[(1,"failed")]);final=self.finish();self.assertEqual(final["state"],"succeeded")
        self.assertEqual(self.reports(),[(1,"failed"),(2,"passed")])

    def test_unavailable_budget_exhaustion_parks_and_retains(self):
        self.provision();self.drop_methods.update(("submit","lookup"))
        for _ in range(MAX_TRANSPORT_DEFERRALS+1): self.drive()
        self.assertEqual(self.task()["state"],"needs_reconciliation")
        self.assertEqual(self.operation()["state"],"unknown")
        self.assertEqual(self.operation()["transport_deferrals"],MAX_TRANSPORT_DEFERRALS+1)
        self.assertFalse(self.reconcile());self.assertEqual(self.task()["sandbox"]["state"],"ready")
        with closing(self.journal()) as journal: self.assertEqual(journal.db.execute("SELECT count(*) FROM jobs").fetchone()[0],1)

    def test_definite_absence_parks_without_submit(self):
        self.provision();self.due();lease=self.store.claim("before-send",90)
        self.assertIsNotNone(self.store.prepare_next(lease,"running"))
        self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 sec' WHERE id=%s",(self.rid,))
        self.drive("replacement")
        self.assertEqual(self.task()["state"],"needs_reconciliation");self.assertEqual(self.operation()["transport_deferrals"],0)
        with closing(self.journal()) as j:self.assertEqual(j.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)

    def test_auth_rejection_is_not_transport_retry(self):
        self.provision();self.worker_client.token="invalid-token-123456";self.drive()
        self.assertEqual(self.task()["state"],"needs_reconciliation");self.assertEqual(self.operation()["transport_deferrals"],0)
        with closing(self.journal()) as j:self.assertEqual(j.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)

    def test_cancel_receipt_loss_recovered(self):
        self.provision();self.drop_methods.update(("submit","lookup"));self.drive()
        self.assertEqual(self.operation()["state"],"dispatching")
        self.store.cancel(self.rid);self.drop_methods.add("cancel");self.drive()
        self.assertEqual(self.task()["state"],"cancel_requested");self.assertEqual(self.operation()["transport_deferrals"],2)
        self.drop_methods.clear();self.drive("replacement")
        self.assertEqual(self.task()["state"],"canceled");self.assertEqual(self.operation()["state"],"canceled");self.assertEqual(self.reports(),[])
        self.reconcile();self.assertEqual(self.task()["sandbox"]["state"],"destroyed")
