"""Integration tests against actual PostgreSQL, each with an isolated schema."""
import os
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from urllib.request import Request,urlopen
import json

from psycopg import sql, errors
from agent_server import Conflict, make_server, run_once
from persistent_runtime import LostLease
from pg_store import PgStore, initialize, open_db

class PgTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"]
        self.schema="test_"+uuid.uuid4().hex
        initialize(self.dsn,self.schema)
        self.addCleanup(self.drop_schema)
        self.store=self.connect()
        self.addCleanup(self.store.close)

    def connect(self):
        return PgStore(self.dsn,self.schema)

    def drop_schema(self):
        with closing(open_db(self.dsn,"public")) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def submit(self,key="key",gate=False):
        return self.store.submit_task(key,"one two three",gate)[0]

    def expire(self,rid):
        self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 second' WHERE id=%s",(rid,))

    def race(self,fn):
        barrier=threading.Barrier(2)
        def one(i):
            with closing(self.connect()) as db:
                barrier.wait(timeout=5)
                return fn(db,i)
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(one,range(2)))

    def test_concurrent_idempotent_submit(self):
        rows=self.race(lambda db,i:db.submit_task("same","goal"))
        self.assertEqual(rows[0][0],rows[1][0])
        self.assertEqual(sum(row[1] for row in rows),1)
        rid=rows[0][0]
        self.assertEqual(self.store.events(rid),[(1,"queued",0)])
        with self.assertRaises(Conflict): self.store.submit_task("same","changed")
        with self.assertRaises(Conflict): self.store.submit_task("same","goal",True)

    def test_two_workers_claim_once(self):
        rid=self.submit()
        leases=self.race(lambda db,i:db.claim(str(i),30))
        self.assertEqual(sum(x is not None for x in leases),1)
        self.assertEqual(self.store.events(rid),[(1,"queued",0),(2,"claimed",1)])

    def test_skip_locked_claims_other_run(self):
        first=self.submit("first")
        second=self.submit("second")
        with closing(self.connect()) as other:
            with self.store.db.transaction():
                self.store.db.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE",(first,))
                lease=other.claim("other",30)
                self.assertEqual(lease.run_id,second)

    def test_expiry_and_fencing(self):
        rid=self.submit()
        old=self.store.claim("old",30)
        self.expire(rid)
        with self.assertRaises(LostLease): self.store.renew(old,30)
        with closing(self.connect()) as other:
            new=other.claim("new",30)
            self.assertEqual(new.epoch,2)
            with self.assertRaises(LostLease): self.store.append(old,"stale")
            with self.assertRaises(LostLease): self.store.finish_task(old,"stale")
            other.finish_task(new,"valid")
        self.assertEqual(self.store.task(rid)["result"],"valid")
        self.assertEqual(self.store.events(rid),[(1,"queued",0),(2,"claimed",1),(3,"claimed",2),(4,"succeeded",2)])

    def test_renew(self):
        rid=self.submit()
        lease=self.store.claim("a",1)
        self.store.renew(lease,60)
        with closing(self.connect()) as other:
            self.assertIsNone(other.claim("b",30))
        self.store.finish_task(lease,"done")
        self.assertEqual(self.store.task(rid)["state"],"succeeded")

    def test_event_failure_rolls_back_result(self):
        rid=self.submit()
        lease=self.store.claim("a",30)
        self.store.db.execute("ALTER TABLE run_events ADD CONSTRAINT injected CHECK(kind <> 'succeeded')")
        with self.assertRaises(errors.CheckViolation): self.store.finish_task(lease,"partial")
        task=self.store.task(rid)
        self.assertEqual((task["state"],task["result"],task["seq"]),("running",None,2))
        self.store.db.execute("ALTER TABLE run_events DROP CONSTRAINT injected")
        self.store.finish_task(lease,"done")
        self.assertEqual(self.store.events(rid,after=2),[(3,"succeeded",1)])

    def test_approval_cancel_and_late_completion(self):
        rid=self.submit(gate=True)
        approval=self.store.task(rid)["approval_id"]
        self.assertIsNone(self.store.claim("a",30))
        self.store.decide(rid,approval,True)
        self.store.decide(rid,approval,True)
        lease=self.store.claim("a",30)
        self.store.cancel(rid)
        with self.assertRaises(LostLease): self.store.finish_task(lease,"late")
        self.store.acknowledge_cancel(lease)
        self.assertEqual(self.store.task(rid)["state"],"canceled")
        self.assertEqual([e[1] for e in self.store.events(rid)].count("approved"),1)

    def test_expired_cancel_reaped(self):
        rid=self.submit()
        self.store.claim("a",30)
        self.store.cancel(rid)
        self.expire(rid)
        with closing(self.connect()) as other:
            other.reap_canceled()
            self.assertIsNone(other.claim("b",30))
        self.assertEqual(self.store.task(rid)["state"],"canceled")

    def test_http_and_harness(self):
        server=make_server(self.dsn,"token",0,store_factory=lambda dsn:self.connect())
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            base="http://127.0.0.1:%d"%server.server_port
            headers={"Authorization":"Bearer token","Idempotency-Key":"http"}
            req=Request(base+"/runs",headers=headers,data=json.dumps({"goal":"one two three"}).encode())
            with urlopen(req,timeout=5) as response:
                self.assertEqual(response.status,202)
                rid=json.load(response)["run_id"]
            self.assertTrue(run_once(self.dsn,"worker",store_factory=lambda dsn,clock:self.connect()))
            with urlopen(Request(base+"/runs/"+rid,headers=headers),timeout=5) as response:
                self.assertEqual(json.load(response)["result"],"words=3")
            headers["Last-Event-ID"]="2"
            with urlopen(Request(base+"/runs/"+rid+"/events",headers=headers),timeout=5) as response:
                body=response.read().decode()
            self.assertEqual([x for x in body.splitlines() if x.startswith("id:")],["id: 3","id: 4"])
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
