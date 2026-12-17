"""Real PostgreSQL + real HTTP, fake Engine only for deterministic fault injection."""
import base64
import json
import os
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from psycopg import sql

from cluster_control import ClusterControl,probe_one,reserve_cluster
from cluster_nodes import NodeSpec
from command_cluster_nodes import CommandNodeRouter,discover_commands,probe_command
from command_cluster_project import CommandClusterStore,CommandClusterProfile,initialize_command_cluster,COMMAND_TOOL
from command_cluster_worker import CommandScriptedModel,step
from command_cas import CommandCAS
from command_registry import CommandRegistry
from command_service import command_server
from managed_control import reconcile_one
from managed_project import ManagedProvider
from pg_store import open_db
from project_manifest import REPORT,SOURCE_A
from test_command_registry import FakeBackend
from workspace_store import FIXED_CONTENT

CONTROL={"a":"command-cluster-a-control-token","b":"command-cluster-b-control-token"}
WORKER={"a":"command-cluster-a-worker-token","b":"command-cluster-b-worker-token"}
CID="e"*32


class ClusterCommandTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"];self.schema="command_test_"+uuid.uuid4().hex
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.backends={n:FakeBackend() for n in ("a","b")};self.regs={};self.servers={};self.ports={};self.drops={n:set() for n in self.backends}
        for n,b in self.backends.items():
            self.regs[n]=CommandRegistry(self.root/n,b,1,True);self.addCleanup(self.regs[n].close);self.regs[n].pump();self.start_node(n)
        self.addCleanup(self.close_servers)
        nodes=[NodeSpec(n,f"http://127.0.0.1:{self.ports[n]}",1) for n in ("a","b")]
        bindings=discover_commands(nodes,CONTROL,FakeBackend.image,True)
        self.profile=CommandClusterProfile(provider_ref="managed-project:"+CID,image_id=FakeBackend.image)
        initialize_command_cluster(self.dsn,self.profile,bindings,self.schema);self.addCleanup(self.drop_schema)
        self.store=CommandClusterStore(self.dsn,self.profile,self.schema);self.addCleanup(self.store.close)
        self.control=ClusterControl(self.dsn,self.schema,CID);self.addCleanup(self.control.close)
        self.ctrl=CommandNodeRouter(CID,bindings,CONTROL,"control",self.control.route,FakeBackend.image,True)
        self.worker=CommandNodeRouter(CID,bindings,WORKER,"worker",self.control.route,FakeBackend.image,True)
        self.provider=ManagedProvider(self.control,self.worker,CommandCAS(self.root/"cas"));self.model=CommandScriptedModel()
        self.run=self.store.submit_task("key","repair")[0];self.probe()

    def start_node(self,n):
        s=command_server(self.root/n,self.backends[n],1,CONTROL[n],WORKER[n],port=self.ports.get(n,0),after_effect=lambda m,r:m in self.drops[n])
        t=threading.Thread(target=s.serve_forever,kwargs={"poll_interval":.02},daemon=True);t.start();self.ports[n]=s.server_address[1];self.servers[n]=(s,t)
    def stop_node(self,n):
        s,t=self.servers.pop(n);s.shutdown();s.server_close();t.join(5)
    def close_servers(self):
        for n in list(self.servers):self.stop_node(n)
    def drop_schema(self):
        with closing(open_db(self.dsn,"public")) as db:db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
    def probe(self):
        self.store.db.execute("UPDATE sandbox_nodes SET next_probe=clock_timestamp()")
        for _ in range(2):self.assertTrue(probe_one(self.control,WORKER,"monitor",True,probe_fn=lambda b,t,h:probe_command(b,t,h,FakeBackend.image)))
    def due(self):
        for table in ("checkpoints","harness_operations","sandbox_resources"):self.store.db.execute("UPDATE "+table+" SET available_at=clock_timestamp()")
    def drive(self,worker="worker"):
        self.due();return step(self.store,self.model,self.provider,worker)
    def reconcile(self):
        self.due();return reconcile_one(self.control,self.ctrl,"control")
    def task(self,rid=None):return self.store.task(rid or self.run)
    def op(self,rid=None):return [o for o in self.task(rid)["operations"] if o["tool_name"]==COMMAND_TOOL][-1]
    def pump(self,finish=False):
        for n,r in self.regs.items():
            r.pump()
            for c in self.backends[n].objects.values():
                if c["status"]=="running":
                    if finish:
                        row=r.db.execute("SELECT payload FROM commands WHERE execution_id=?",(c["labels"]["agent.command.execution"],)).fetchone()
                        p=json.loads(row[0]);source=next(f["content"] for f in p["files"] if f["path"]==SOURCE_A)
                        c.update(status="exited",exit_code=int(source!=FIXED_CONTENT),log=b"running\nfinished\n")
                    else:c["log"]=b"running\n"
    def until_dispatch(self):
        for _ in range(25):
            self.reconcile();self.drive()
            t=self.task()
            if any(o["tool_name"]==COMMAND_TOOL and o["state"] in ("dispatching","running") for o in t["operations"]):return
        self.fail("no command dispatch")
    def finish(self,runs):
        for i in range(140):
            self.pump(finish=i%4==0);self.reconcile()
            if i%7==0:self.probe()
            ts=[self.task(r) for r in runs]
            if all(t["state"] in ("succeeded","failed","canceled","needs_reconciliation") for t in ts):return ts
            self.drive("worker"+str(i%2))
        self.fail("not terminal")
    def test_two_runs_and_report_transaction(self):
        other=self.store.submit_task("other","repair two")[0];ts=self.finish([self.run,other])
        self.assertTrue(all("Docker command repair verified" in (t["result"] or "") for t in ts),ts)
        self.assertEqual({t["sandbox"]["node_id"] for t in ts},{"a","b"})
        for t in ts:
            ops=[o for o in t["operations"] if o["tool_name"]==COMMAND_TOOL]
            self.assertEqual([json.loads(o["output"])["status"] for o in ops],["failed","passed"])
            self.assertTrue(all(o["command_receipt"]["provider_state"]=="completed" for o in ops))
            self.assertEqual(len({o["command_receipt"]["container_id"] for o in ops}),2)
            self.assertEqual([o["command_receipt"]["next_offset"] for o in ops],[17,17])
            self.assertEqual([v for v, in self.store.db.execute("SELECT version FROM workspace_revisions WHERE run_id=%s AND path=%s ORDER BY version",(t["run_id"],REPORT))], [1,2])
        # Fake engine independently chooses IDs starting at 1; distinguish node+ID.
        for _ in range(4):self.reconcile()
        self.assertTrue(all(self.task(r)["sandbox"]["state"]=="destroyed" for r in (self.run,other)))
    def test_lost_submit_node_outage_original_receipt(self):
        # Drop both HTTP responses before the worker receives acceptance.
        self.drops["a"].update(("submit","lookup"));self.until_dispatch()
        op=self.op();self.assertEqual(self.task()["sandbox"]["node_id"],"a")
        oid=op["operation_id"];receipt=self.regs["a"].command(oid);self.assertIsNotNone(receipt)
        self.stop_node("a");self.probe();self.drive("replacement")
        self.assertEqual(self.op()["transport_deferrals"],2)
        self.assertIsNone(self.regs["b"].command(oid))
        other=self.store.submit_task("other","repair")[0]
        with self.store.db.transaction():
            self.store.db.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE",(other,));reserve_cluster(self.store.db,other)
        self.assertEqual(self.task(other)["sandbox"]["node_id"],"b")
        self.store.cancel(other)
        self.start_node("a");self.drops["a"].clear();self.probe()
        for _ in range(5):self.pump(finish=True)
        self.drive("takeover");self.assertEqual(self.op()["execution_id"],receipt["execution_id"])
        self.assertEqual(self.finish([self.run])[0]["state"],"succeeded")

    def test_invalid_receipt_parks_without_report_or_cleanup(self):
        self.until_dispatch();self.assertEqual(self.task()["sandbox"]["node_id"],"a")
        for _ in range(4):self.pump()
        self.drive();op=self.op();self.assertTrue(op.get("command_receipt"),op)
        previous=op["command_receipt"]["log_b64"];oid=op["operation_id"]
        # Simulate a broken provider ledger violating monotonic byte prefix.
        self.regs["a"].db.execute("UPDATE commands SET log=? WHERE oid=?",(b"changed",oid))
        self.drive("replacement")
        self.assertEqual(self.task()["state"],"needs_reconciliation")
        self.assertEqual(self.op()["command_receipt"]["log_b64"],previous)
        self.assertFalse(self.reconcile());self.assertEqual(self.task()["sandbox"]["state"],"ready")
        self.assertFalse(any(f["path"]==REPORT for f in self.task()["workspace"]["files"]))

    def test_cancel_is_confirmed_before_destroy(self):
        self.until_dispatch()
        for _ in range(4):self.pump()
        self.drive();self.store.cancel(self.run)
        self.drive();self.assertNotEqual(self.task()["state"],"canceled")
        self.pump();self.pump();self.drive();self.assertEqual(self.task()["state"],"canceled")
        self.reconcile();self.assertEqual(self.task()["sandbox"]["state"],"destroyed")
        self.assertEqual(self.backends["a"].objects,{})
