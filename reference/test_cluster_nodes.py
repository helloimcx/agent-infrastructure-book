"""Real independent HTTP provider volumes and pure placement policy tests."""
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path

from managed_driver import DriverRegistry
from sandbox_http_service import make_provider_server
from cluster_nodes import NodeSpec,NodeBinding,specs,discover,choose_node,NodeRouter,probe,validate_tokens
from remote_sandbox import ProviderRejected,TransportUnavailable
from test_project_runner import payload
from workspace_tools import digest

CONTROL={"a":"control-node-a-12345678","b":"control-node-b-12345678"}
WORKER={"a":"worker-node-a-12345678","b":"worker-node-b-12345678"}
CLUSTER="c"*32

class NodeServer:
    def __init__(self,name,root,port=0,after=lambda m,r:False):
        self.server=make_provider_server(root,CONTROL[name],WORKER[name],port=port,after_effect=after)
        self.port=self.server.server_address[1];self.url=f"http://127.0.0.1:{self.port}"
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={"poll_interval":.02},daemon=True);self.thread.start()
    def close(self): self.server.shutdown();self.server.server_close();self.thread.join(5)

class ClusterNodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.drivers={};self.servers={}
        for name in ("a","b"):
            driver=DriverRegistry(self.root/name,True);self.drivers[name]=driver;self.addCleanup(driver.close)
            self.servers[name]=NodeServer(name,self.root/name)
        self.addCleanup(self.close_servers)
    def close_servers(self):
        for server in self.servers.values(): server.close()
        self.servers.clear()
    def inventory(self): return [NodeSpec(name,server.url,1) for name,server in sorted(self.servers.items())]
    def test_capacity_policy_and_config_validation(self):
        self.assertEqual(choose_node([("a",2,True,1,8),("b",4,True,1,9)]),"b")
        self.assertEqual(choose_node([("a",1,False,0,0),("b",1,True,1,3)]),None)
        self.assertEqual(choose_node([("a",1,True,0,2),("b",1,True,0,1)]),"b")
        raw=[dict(node_id=n.node_id,url=n.url,capacity=n.capacity) for n in self.inventory()]
        self.assertEqual(specs(raw,True),self.inventory())
        with self.assertRaises(ValueError): specs(raw)
        with self.assertRaises(ValueError): specs(raw+[raw[0]],True)
        with self.assertRaises(ValueError): validate_tokens(self.inventory(),{"a":CONTROL["a"],"b":CONTROL["a"]})
    def test_discovery_and_duplicate_registry_rejected(self):
        bindings=discover(self.inventory(),CONTROL,True)
        self.assertEqual([b.provider_id for b in bindings],[self.drivers[n].identity for n in ("a","b")])
        self.servers.pop("b").close();self.servers["b"]=NodeServer("b",self.root/"a")
        with self.assertRaises(ValueError): discover(self.inventory(),CONTROL,True)
    def test_pinned_route_no_fallback_during_outage(self):
        bindings=discover(self.inventory(),CONTROL,True);routes={"a"*32:("a",bindings[0].provider_id,"healthy"),"b"*32:("b",bindings[1].provider_id,"healthy")}
        control=NodeRouter(CLUSTER,bindings,CONTROL,"control",lambda rid,run:routes[rid],True)
        worker=NodeRouter(CLUSTER,bindings,WORKER,"worker",lambda rid,run:routes[rid],True)
        run="d"*32;rid="a"*32;oid=run+":1:0";j=control.lifecycle(rid,run,1,"create");p=payload()
        receipt=worker.invoke(rid,run,j,1,"submit",oid,digest(p),p)
        port=self.servers["a"].port;self.servers.pop("a").close()
        self.assertEqual(probe(bindings[0],WORKER["a"],True),"unavailable")
        with self.assertRaises(TransportUnavailable): worker.invoke(rid,run,j,2,"lookup",oid)
        self.assertIsNone(self.drivers["b"].row(rid))
        other=control.lifecycle("b"*32,"e"*32,1,"create");self.assertNotEqual(j,other)
        self.servers["a"]=NodeServer("a",self.root/"a",port);self.assertEqual(probe(bindings[0],WORKER["a"],True),"healthy")
        self.drivers["a"].pump();result=worker.invoke(rid,run,j,3,"lookup",oid)
        self.assertEqual(result["execution_id"],receipt["execution_id"]);self.assertEqual(result["result"]["status"],"passed")
    def test_replacement_quarantined_and_not_routed(self):
        bindings=discover(self.inventory(),CONTROL,True);port=self.servers["a"].port;self.servers.pop("a").close()
        with closing(DriverRegistry(self.root/"replacement",True)): pass
        self.servers["a"]=NodeServer("a",self.root/"replacement",port)
        self.assertEqual(probe(bindings[0],WORKER["a"],True),"quarantined")
        router=NodeRouter(CLUSTER,bindings,CONTROL,"control",lambda r,run:("a",bindings[0].provider_id,"quarantined"),True)
        with self.assertRaises(ProviderRejected): router.lifecycle("a"*32,"d"*32,1,"create")
        # Even when a stale health view says healthy, identity pinning rejects replacement.
        router.route=lambda r,run:("a",bindings[0].provider_id,"healthy")
        with self.assertRaises(ProviderRejected): router.lifecycle("a"*32,"d"*32,1,"create")
