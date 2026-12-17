"""Real PostgreSQL scheduler, two actual independent provider servers and failure injection."""
import json
import os
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from psycopg import sql,errors

from pg_store import open_db
from persistent_runtime import LostLease
from cluster_nodes import NodeSpec,NodeBinding,discover,NodeRouter
from cluster_control import ClusterControl,reserve_cluster,probe_one,initialize_nodes
from cluster_project import ClusterProfile,ClusterProjectStore,initialize_cluster
from managed_driver import DriverRegistry
from managed_project import ManagedProvider
from managed_control import reconcile_one
from manifest_cas import ManifestCAS
from project_manifest import REPORT
from project_journal import ProjectJournal
from project_store import TEST_TOOL
from project_worker import ProjectScriptedModel,step
from test_cluster_nodes import NodeServer,CONTROL,WORKER,CLUSTER


class ClusterTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"];self.schema="cluster_test_"+uuid.uuid4().hex
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.servers={};self.drivers={};self.drops={"a":set(),"b":set()};self.ports={}
        for name in ("a","b"):
            self.drivers[name]=DriverRegistry(self.root/name,True);self.addCleanup(self.drivers[name].close)
            self.start_node(name)
        self.addCleanup(self.close_servers)
        nodes=[NodeSpec(n,self.servers[n].url,1) for n in ("a","b")];self.bindings=discover(nodes,CONTROL,True)
        self.profile=ClusterProfile(provider_ref="managed-project:"+CLUSTER)
        initialize_cluster(self.dsn,self.profile,self.bindings,self.schema);self.addCleanup(self.drop_schema)
        self.store=ClusterProjectStore(self.dsn,self.profile,self.schema);self.addCleanup(self.store.close)
        self.control=ClusterControl(self.dsn,self.schema,CLUSTER);self.addCleanup(self.control.close)
        self.ctrl_router=NodeRouter(CLUSTER,self.bindings,CONTROL,"control",self.control.route,True)
        self.worker_router=NodeRouter(CLUSTER,self.bindings,WORKER,"worker",self.control.route,True)
        self.provider=ManagedProvider(self.control,self.worker_router,ManifestCAS(self.root/"runtime"));self.model=ProjectScriptedModel()
        self.rid=self.store.submit_task("key","repair cluster project")[0]
        self.probe_all()

    def start_node(self,name,root=None):
        self.servers[name]=NodeServer(name,root or self.root/name,self.ports.get(name,0),lambda method,result:method in self.drops[name]);self.ports[name]=self.servers[name].port
    def stop_node(self,name): self.servers.pop(name).close()
    def close_servers(self):
        for name in list(self.servers): self.stop_node(name)
    def drop_schema(self):
        with closing(open_db(self.dsn,"public")) as db: db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
    def probe_all(self):
        self.store.db.execute("UPDATE sandbox_nodes SET next_probe=clock_timestamp()")
        for _ in range(2): self.assertTrue(probe_one(self.control,WORKER,"monitor",True))
    def status(self): return {n["node_id"]:n for n in self.control.nodes()}
    def task(self,rid=None): return self.store.task(rid or self.rid)
    def due(self):
        self.store.db.execute("UPDATE checkpoints SET available_at=clock_timestamp()")
        self.store.db.execute("UPDATE harness_operations SET available_at=clock_timestamp()")
        self.store.db.execute("UPDATE sandbox_resources SET available_at=clock_timestamp()")
    def reserve(self,rid=None):
        rid=rid or self.rid
        with self.store.db.transaction():
            self.store.db.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE",(rid,));return reserve_cluster(self.store.db,rid)
    def reconcile(self,worker="control"):
        self.due();return reconcile_one(self.control,self.ctrl_router,worker)
    def drive(self,worker="runtime"):
        self.due();return step(self.store,self.model,self.provider,worker)
    def until_waiting(self):
        for _ in range(12):
            self.drive()
            task=self.task()
            if task["sandbox"]: return task
        self.fail("resource not reserved")
    def operation(self): return [o for o in self.task()["operations"] if o["tool_name"]==TEST_TOOL][-1]
    def provision(self): self.until_waiting();self.assertTrue(self.reconcile());self.assertEqual(self.task()["sandbox"]["state"],"ready")
    def reports(self,rid): return [(v,json.loads(c)["status"]) for v,c in self.store.db.execute("SELECT version,content FROM workspace_revisions WHERE run_id=%s AND path=%s ORDER BY version",(rid,REPORT)).fetchall()]
    def finish(self,rids):
        for i in range(100):
            if i%5==0: self.probe_all()
            self.reconcile("control"+str(i%2))
            for d in self.drivers.values(): d.pump()
            tasks=[self.task(r) for r in rids]
            if all(t["state"] in ("succeeded","failed","canceled","needs_reconciliation") for t in tasks): return tasks
            self.drive("worker"+str(i%2))
        self.fail("runs not terminal")

    def test_two_runs_different_nodes_and_cleanup(self):
        r2=self.store.submit_task("key2","repair other")[0]
        tasks=self.finish([self.rid,r2]);self.assertTrue(all(t["state"]=="succeeded" for t in tasks),tasks)
        self.assertEqual({t["sandbox"]["node_id"] for t in tasks},{"a","b"})
        self.assertEqual(len({t["sandbox"]["identity"] for t in tasks}),2)
        for rid in (self.rid,r2): self.assertEqual(self.reports(rid),[(1,"failed"),(2,"passed")])
        for _ in range(3): self.reconcile()
        self.assertTrue(all(self.task(r)["sandbox"]["state"]=="destroyed" for r in (self.rid,r2)))
        self.assertTrue(all(n["active"]==0 for n in self.status().values()))

    def test_concurrent_capacity_no_oversubscription(self):
        rids=[self.rid]+[self.store.submit_task("key"+str(i),"repair")[0] for i in (2,3)]
        barrier=threading.Barrier(3);out=[];exc=[]
        def run(r):
            try:
                with closing(open_db(self.dsn,self.schema)) as db:
                    barrier.wait(timeout=5)
                    with db.transaction():
                        db.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE",(r,));out.append(reserve_cluster(db,r))
            except Exception as e: exc.append(e)
        threads=[threading.Thread(target=run,args=(r,)) for r in rids]
        for t in threads:t.start()
        for t in threads:t.join(15)
        self.assertEqual(exc,[]);self.assertEqual(len(out),3);self.assertEqual(sum(x is not None for x in out),2)
        self.assertEqual([n["active"] for n in self.status().values()],[1,1])

    def test_probe_epoch_fences_late_health_and_stale_excluded(self):
        self.store.db.execute("UPDATE sandbox_nodes SET next_probe=CASE WHEN node_id='a' THEN clock_timestamp() ELSE clock_timestamp()+interval '30 sec' END")
        stale=self.control.claim_probe("first");self.assertEqual(stale.binding.node_id,"a")
        self.store.db.execute("UPDATE sandbox_nodes SET probe_expiry=clock_timestamp()-interval '1 sec' WHERE node_id='a'")
        current=self.control.claim_probe("second");self.assertGreater(current.epoch,stale.epoch)
        self.control.confirm_probe(current,"unavailable")
        with self.assertRaises(LostLease): self.control.confirm_probe(stale,"healthy")
        self.store.db.execute("UPDATE sandbox_nodes SET healthy_until=clock_timestamp()-interval '1 sec' WHERE node_id='b'")
        self.assertEqual(self.status()["b"]["health"],"stale");self.assertIsNone(self.reserve())
        self.probe_all();self.assertIsNotNone(self.reserve())

    def test_outage_before_provision_and_new_run_healthy_node(self):
        rid,_,_=self.reserve();self.assertEqual(self.task()["sandbox"]["node_id"],"a")
        self.stop_node("a");self.probe_all();self.assertEqual(self.status()["a"]["health"],"unavailable")
        self.assertFalse(self.reconcile());r2=self.store.submit_task("key2","other")[0];other=self.reserve(r2)
        self.assertEqual(self.task(r2)["sandbox"]["node_id"],"b");self.assertTrue(self.reconcile())
        self.assertEqual(self.task(r2)["sandbox"]["state"],"ready");self.assertEqual(self.task()["sandbox"]["state"],"provisioning")
        self.assertIsNone(self.drivers["b"].row(rid));self.start_node("a");self.probe_all();self.assertTrue(self.reconcile())
        self.assertEqual(self.task()["sandbox"]["resource_id"],rid);self.assertEqual(self.task()["sandbox"]["node_id"],"a")
        self.assertIsNotNone(self.drivers["a"].row(rid));self.assertNotEqual(rid,other[0])

    def test_inflight_network_loss_same_node_and_receipt(self):
        self.provision();self.assertEqual(self.task()["sandbox"]["node_id"],"a")
        self.drops["a"].update(("submit","lookup"));self.drive("first")
        op=self.operation();rid=self.task()["sandbox"]["resource_id"]
        with closing(ProjectJournal(self.root/"a/resources"/rid)) as j: receipt=j.lookup(op["operation_id"])
        self.stop_node("a");self.probe_all();self.drive("replacement")
        self.assertEqual(self.operation()["transport_deferrals"],2);self.assertIsNone(self.drivers["b"].row(rid))
        r2=self.store.submit_task("key2","other")[0];self.reserve(r2);self.assertEqual(self.task(r2)["sandbox"]["node_id"],"b")
        self.reconcile();self.store.cancel(r2)
        self.drops["a"].clear();self.start_node("a");self.probe_all();self.drivers["a"].pump();self.drive("replacement2")
        self.assertEqual(self.operation()["execution_id"],receipt["execution_id"])
        self.assertEqual(self.reports(self.rid),[(1,"failed")]);self.assertEqual(self.finish([self.rid])[0]["state"],"succeeded")

    def test_identity_replacement_quarantine_and_original_rejoin(self):
        rid,_,_=self.reserve();self.reconcile();original=self.task()["sandbox"]["identity"]
        self.stop_node("a")
        with closing(DriverRegistry(self.root/"replaced",True)): pass
        self.start_node("a",self.root/"replaced");self.probe_all();self.assertEqual(self.status()["a"]["health"],"quarantined")
        self.assertEqual(self.reserve()[0],rid);self.assertEqual(self.reserve()[1],"waiting_node")
        r2=self.store.submit_task("key2","other")[0];self.reserve(r2);self.assertEqual(self.task(r2)["sandbox"]["node_id"],"b")
        self.stop_node("a");self.start_node("a");self.probe_all();self.assertEqual(self.status()["a"]["health"],"healthy")
        self.assertEqual(self.reserve(),(rid,"ready",original))

    def test_offline_cleanup_keeps_capacity_until_confirm(self):
        rid,_,_=self.reserve();self.reconcile();self.store.cancel(self.rid)
        self.stop_node("a");self.probe_all();self.assertFalse(self.reconcile())
        self.assertEqual(self.task()["sandbox"]["state"],"draining");self.assertEqual(self.status()["a"]["active"],1)
        r2=self.store.submit_task("key2","other")[0];self.reserve(r2)
        r3=self.store.submit_task("key3","third")[0];self.assertIsNone(self.reserve(r3))
        self.start_node("a");self.probe_all()
        for _ in range(2): self.reconcile()
        self.assertEqual(self.task()["sandbox"]["state"],"destroyed");self.assertIsNone(self.drivers["a"].driver.inspect(rid))
        self.assertIsNotNone(self.reserve(r3));self.assertEqual(self.task(r3)["sandbox"]["node_id"],"a")

    def test_immutable_assignment_and_registry_config(self):
        rid,_,_=self.reserve()
        with self.assertRaises(errors.RaiseException): self.store.db.execute("UPDATE sandbox_resources SET node_id='b' WHERE resource_id=%s",(rid,))
        with self.assertRaises(errors.RaiseException): self.store.db.execute("UPDATE sandbox_nodes SET provider_id=%s WHERE node_id='a'",("0"*32,))
        changed=[NodeBinding("a",self.bindings[0].url,1,"f"*32),self.bindings[1]]
        with self.assertRaises(ValueError): initialize_nodes(self.dsn,self.schema,changed)
        self.assertEqual(self.task()["sandbox"]["node_id"],"a")
