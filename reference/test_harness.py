"""Actual PostgreSQL integration tests; provider is a fixed-probe fixture."""
import os
import unittest
import uuid
from contextlib import closing
from dataclasses import replace

from psycopg import sql, errors
from pg_store import open_db
from persistent_runtime import LostLease
from harness_store import HarnessProfile, HarnessStore, initialize_harness
from harness_worker import HarnessScriptedModel, step, validate_batch
from unified_store import PgFixture, PARKED
from unified_worker import ProtocolError

class Crash(BaseException): pass

class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"]
        self.setup_harness(HarnessProfile())

    def setup_harness(self,profile):
        self.profile=profile
        self.schema="harness_test_"+uuid.uuid4().hex
        initialize_harness(self.dsn,profile,self.schema)
        self.addCleanup(self.drop,self.schema)
        self.store=HarnessStore(self.dsn,profile,self.schema)
        self.addCleanup(self.store.close)
        self.provider=PgFixture(self.dsn,self.schema,duration=60)
        self.addCleanup(self.provider.close)
        self.rid=self.store.submit_task("key","inspect environment")[0]
        self.model=HarnessScriptedModel()

    def drop(self,schema):
        with closing(open_db(self.dsn,"public")) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def task(self): return self.store.task(self.rid)
    def states(self): return [op["state"] for op in self.task()["operations"]]
    def count(self): return self.provider.db.execute("SELECT count(*) FROM fixture_executions").fetchone()[0]
    def run_step(self,worker="a",**kw): return step(self.store,self.model,self.provider,worker,**kw)
    def expire(self): self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 second' WHERE id=%s",(self.rid,))
    def due(self):
        self.store.db.execute("UPDATE checkpoints SET available_at=clock_timestamp() WHERE run_id=%s",(self.rid,))
        self.store.db.execute("UPDATE harness_operations SET available_at=clock_timestamp() WHERE run_id=%s",(self.rid,))
    def ready(self):
        self.due()
        self.provider.db.execute("UPDATE fixture_executions SET ready_at=clock_timestamp()-interval '1 second'")

    def test_multiple_rounds_batch_barrier_and_history(self):
        self.run_step(); self.assertEqual(self.states(),["planned","planned"])
        self.run_step(); self.assertEqual(self.states(),["running","planned"])
        self.run_step(); self.assertEqual((self.states(),self.count()),(["running","running"],2))
        self.assertEqual(self.task()["state"],"waiting_remote")
        self.assertFalse(self.run_step())
        # Complete the second call first; its observation is durable but not yet in history.
        second=self.task()["operations"][1]["operation_id"]
        self.provider.db.execute("UPDATE fixture_executions SET ready_at=clock_timestamp()-interval '1 second' WHERE operation_id=%s",(second,))
        self.due()
        self.store.db.execute("UPDATE harness_operations SET available_at=clock_timestamp()+interval '1 minute' WHERE position=0")
        self.run_step("b"); self.assertEqual(self.states(),["running","completed"])
        self.assertEqual(self.task()["phase"],"tool")
        self.assertEqual(self.store.db.execute("SELECT jsonb_array_length(history) FROM checkpoints WHERE run_id=%s",(self.rid,)).fetchone()[0],2)
        self.ready()
        with closing(HarnessStore(self.dsn,self.profile,self.schema)) as other:
            self.assertTrue(step(other,self.model,self.provider,"replacement"))
        self.assertEqual(self.task()["phase"],"final_model")
        history=self.store.db.execute("SELECT history FROM checkpoints WHERE run_id=%s",(self.rid,)).fetchone()[0]
        self.assertEqual([m["tool_call_id"] for m in history[-2:]],["probe-1-0","probe-1-1"])
        self.run_step(); self.assertEqual(self.states(),["completed","completed","planned"])
        self.run_step(); self.ready(); self.run_step(); self.run_step()
        self.assertEqual((self.task()["state"],self.count(),self.task()["usage"]["known_calls"]),("succeeded",3,3))
        self.assertEqual(self.task()["result"],"Probe results: sandbox-ok, sandbox-ok, sandbox-ok")
        self.assertEqual([op["round"] for op in self.task()["operations"]],[1,1,2])
        seq=[e[0] for e in self.store.events(self.rid)]
        self.assertEqual(seq,list(range(1,len(seq)+1)))

    def test_crash_after_provider_acceptance_before_local_observation(self):
        self.run_step()
        def crash(): raise Crash()
        with self.assertRaises(Crash): self.run_step(after_dispatch=crash)
        self.assertEqual((self.states(),self.count()),(["dispatching","planned"],1))
        self.expire(); self.ready(); self.run_step("replacement")
        self.assertEqual((self.states(),self.count()),(["completed","planned"],1))
        self.run_step(); self.assertEqual(self.count(),2)

    def test_missing_dispatch_parks_before_sibling(self):
        self.run_step()
        lease=self.store.claim("old",30)
        self.store.prepare(lease,"running")
        self.expire(); self.run_step("replacement")
        self.assertEqual((self.task()["state"],self.states(),self.count()),(PARKED,["unknown","planned"],0))
        self.assertFalse(self.run_step())

    def test_cancel_multiple_active_and_preserve_completed(self):
        self.run_step(); self.run_step(); self.run_step()
        first=self.task()["operations"][0]["operation_id"]
        self.provider.db.execute("UPDATE fixture_executions SET ready_at=clock_timestamp()-interval '1 second' WHERE operation_id=%s",(first,))
        self.store.cancel(self.rid)
        self.run_step(); self.assertEqual(self.task()["state"],"cancel_requested")
        self.due(); self.run_step()
        self.assertEqual((self.task()["state"],self.states(),self.count()),("canceled",["completed","canceled"],2))
        self.assertEqual(self.task()["operations"][0]["output"],"sandbox-ok")
        self.assertEqual(self.task()["usage"]["known_calls"],1)

    def test_cancel_with_queued_sibling(self):
        self.run_step(); self.run_step()
        self.assertEqual(self.task()["state"],"queued")
        self.store.cancel(self.rid)
        self.assertEqual(self.task()["state"],"cancel_requested")
        self.run_step()
        self.assertEqual((self.task()["state"],self.states(),self.count()),("canceled",["canceled","canceled"],1))

    def test_budget_stops_second_batch_before_dispatch(self):
        self.setup_harness(replace(self.profile,max_calls=2))
        self.run_step(); self.run_step(); self.run_step(); self.ready(); self.run_step(); self.run_step(); self.run_step()
        self.assertEqual((self.task()["state"],self.count(),len(self.states())),("failed",2,2))
        self.assertEqual(self.task()["usage"]["reserved_calls"],2)

    def test_model_settled_but_uncommitted_not_replayed(self):
        class CrashModel(HarnessScriptedModel):
            def complete(self,phase,history,settle):
                super().complete(phase,history,settle)
                raise Crash()
        self.model=CrashModel()
        with self.assertRaises(Crash): self.run_step()
        self.model=HarnessScriptedModel(); self.expire(); self.run_step("replacement")
        self.assertEqual((self.task()["state"],self.task()["usage"]["unapplied_calls"],self.count()),(PARKED,1,0))

    def test_atomic_batch_rolls_back_if_event_fails(self):
        self.store.db.execute("ALTER TABLE run_events ADD CONSTRAINT injected CHECK(kind <> 'model_committed')")
        with self.assertRaises(errors.CheckViolation): self.run_step()
        self.assertEqual(self.states(),[])
        self.assertEqual(self.task()["phase"],"first_model")
        self.assertEqual(self.task()["usage"]["unapplied_calls"],1)

    def test_stale_worker_cannot_observe(self):
        self.run_step(); lease=self.store.claim("old",30)
        oid,digest,*_=self.store.prepare(lease,"running")
        obs=self.provider.start(oid,digest)
        self.expire(); self.run_step("replacement")
        with self.assertRaises(LostLease): self.store.observe(lease,oid,obs)
        self.assertEqual(self.count(),1)

    def test_direct_answer(self):
        class Direct(HarnessScriptedModel):
            def complete(self,phase,history,settle):
                settle(None,{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2})
                return "stop",{"role":"assistant","content":"No probe needed"}
        self.model=Direct(); self.run_step()
        self.assertEqual((self.task()["state"],self.count()),("succeeded",0))

    def test_invalid_batch_never_dispatches(self):
        class Duplicate(HarnessScriptedModel):
            def complete(self,phase,history,settle):
                reason,msg=super().complete(phase,history,settle)
                msg["tool_calls"][1]=msg["tool_calls"][0]
                return reason,msg
        self.model=Duplicate(); self.run_step()
        self.assertEqual((self.task()["state"],self.states(),self.count()),(PARKED,[],0))

    def test_reused_id_across_rounds_rejected(self):
        _,message=self.model.complete("first_model",[],lambda *_:None)
        first=validate_batch("tool_calls",message,[])
        with self.assertRaises(ProtocolError): validate_batch("tool_calls",message,[first])
        first["tool_calls"]*=3
        with self.assertRaises(ProtocolError): validate_batch("tool_calls",first,[])
