"""Real HTTP capability handshake, CAS and receipt monotonicity without PG/Docker."""
import base64
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path

from command_cluster_nodes import discover_commands,CommandNodeRouter,probe_command
from command_observation import normalize_receipt
from command_cas import CommandCAS
from command_registry import CommandRegistry
from command_service import command_server
from cluster_nodes import NodeSpec
from remote_sandbox import ProviderRejected,TransportUnavailable
from test_command_registry import FakeBackend,payload,CONTROL,WORKER,OID,RID,RUN
from workspace_tools import digest


class CommandClusterContractTests(unittest.TestCase):
    def test_command_cas_distinct_command_and_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            cas=CommandCAS(directory);a=payload();b=dict(a,timeout=5);c=dict(a,command="python-unittest")
            refs=[cas.put(RUN,p) for p in (a,b,c)]
            self.assertEqual(len(set(refs)),3)
            for ref,p in zip(refs,(a,b,c)):self.assertEqual(cas.get(RUN,ref),p)
            with self.assertRaises(FileNotFoundError):cas.get("c"*32,refs[0])

    def test_receipt_state_and_log_prefix(self):
        p=payload();sha=digest(p)
        def receipt(state,log=b"",cid="a"*64,code=None):
            return {"operation_id":OID,"digest":sha,"execution_id":"b"*32,"state":state,
                    "result":{"container_id":cid,"log_b64":base64.b64encode(log).decode(),"log_truncated":False,"exit_code":code,"oom":False}}
        a=normalize_receipt(OID,sha,p,receipt("running",b"first"))
        b=normalize_receipt(OID,sha,p,receipt("completed",b"first\nsecond",code=0),a)
        self.assertEqual(b.status,"passed");self.assertIn("first",b.report(p))
        for bad in (receipt("running",b"bad"),receipt("pending",cid=None),receipt("completed",b"first",code=None),
                    receipt("running",b"first",cid="c"*64),receipt("unknown",b"first")):
            with self.assertRaises(ValueError):normalize_receipt(OID,sha,p,bad,a)

    def test_capabilities_image_capacity_supervisor_freshness(self):
        with tempfile.TemporaryDirectory() as directory,closing(CommandRegistry(directory,FakeBackend(),1,True)) as reg:
            backend=reg.backend
            with command_server(directory,backend,1,CONTROL,WORKER,port=0) as server:
                t=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.02},daemon=True);t.start()
                try:
                    spec=NodeSpec("a",f"http://127.0.0.1:{server.server_address[1]}",1)
                    b=discover_commands([spec],{"a":CONTROL},backend.image,True)[0]
                    self.assertEqual(probe_command(b,WORKER,True,backend.image),"unavailable")
                    reg.pump();self.assertEqual(probe_command(b,WORKER,True,backend.image),"healthy")
                    self.assertEqual(probe_command(b,WORKER,True,"sha256:"+"f"*64),"quarantined")
                    with self.assertRaises(ProviderRejected):discover_commands([NodeSpec("a",spec.url,2)],{"a":CONTROL},backend.image,True)
                    router=CommandNodeRouter("c"*32,[b],{"a":CONTROL},"control",lambda rid,run:("a",b.provider_id,"healthy"),backend.image,True)
                    identity=router.lifecycle(RID,RUN,1,"create");self.assertEqual(len(identity),32)
                    reg.db.execute("UPDATE supervisor_status SET seen=seen-30")
                    self.assertEqual(probe_command(b,WORKER,True,backend.image),"unavailable")
                finally:server.shutdown();t.join(5)
