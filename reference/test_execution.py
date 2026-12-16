"""Real PostgreSQL and independent SQLite receipt tests; actual fixed subprocess suite."""
import json
import os
import tempfile
import unittest
import uuid
from contextlib import closing

from psycopg import sql
from execution_journal import Journal
from execution_runner import run_snapshot
from execution_store import ExecutionProfile, ExecutionStore, initialize_execution, TEST_TOOL
from execution_worker import ExecutionScriptedModel, step
from pg_store import open_db
from persistent_runtime import LostLease
from unified_store import PARKED
from workspace_store import FIXED_CONTENT, SEED_CONTENT
from workspace_worker import _batch, _call, _answer


class Crash(BaseException): pass


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"]
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.journal=Journal(self.temp.name,True)
        self.addCleanup(self.journal.close)
        self.profile=ExecutionProfile(provider_ref="calculator:"+self.journal.identity)
        self.schema="execution_test_"+uuid.uuid4().hex
        initialize_execution(self.dsn,self.profile,self.schema)
        self.addCleanup(self.drop)
        self.store=ExecutionStore(self.dsn,self.profile,self.schema)
        self.addCleanup(self.store.close)
        self.rid=self.store.submit_task("key","repair demo calculator")[0]
        self.model=ExecutionScriptedModel()

    def drop(self):
        with closing(open_db(self.dsn,"public")) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def task(self): return self.store.task(self.rid)
    def drive(self,worker="a",**kwargs): return step(self.store,self.model,self.journal,worker,**kwargs)
    def due(self):
        self.store.db.execute("UPDATE checkpoints SET available_at=clock_timestamp() WHERE run_id=%s",(self.rid,))
        self.store.db.execute("UPDATE harness_operations SET available_at=clock_timestamp() WHERE run_id=%s",(self.rid,))
    def expire(self):
        self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 second' WHERE id=%s",(self.rid,))
    def before_test(self):
        self.drive(); self.drive(); self.drive()
        self.assertEqual(self.task()["operations"][-1]["tool_name"],TEST_TOOL)
        self.assertEqual(self.task()["operations"][-1]["state"],"planned")
    def pump(self):
        with closing(Journal(self.temp.name)) as runner:
            job=runner.claim()
            if job:
                oid,payload=job
                runner.finish(oid,run_snapshot(payload,lambda:runner.canceled(oid),lambda log:runner.log(oid,log)))
                return True
            return False
    def run_all(self):
        for _ in range(50):
            if self.task()["state"] in ("succeeded","failed","canceled",PARKED):
                return
            self.pump(); self.due()
            self.assertTrue(self.drive())
        self.fail("run did not complete")
    def count(self):
        return self.journal.db.execute("SELECT count(*) FROM jobs").fetchone()[0]

    def test_real_repair_version_bound_evidence(self):
        self.before_test(); self.drive()
        self.assertEqual(self.task()["state"],"waiting_remote")
        self.pump(); self.due()
        with closing(ExecutionStore(self.dsn,self.profile,self.schema)) as other:
            self.assertTrue(step(other,self.model,self.journal,"replacement"))
        self.run_all()
        task=self.task()
        self.assertEqual(task["state"],"succeeded")
        self.assertEqual(task["workspace"]["files"][0]["content"],FIXED_CONTENT)
        ops=[o for o in task["operations"] if o["tool_name"]==TEST_TOOL]
        results=[json.loads(o["output"]) for o in ops]
        self.assertEqual([(r["version"],r["status"],r["exit_code"]) for r in results],[(1,"failed",1),(2,"passed",0)])
        self.assertIn("4/4 passed",results[-1]["log"])
        self.assertEqual(results[-1]["sha256"],task["workspace"]["files"][0]["sha256"])
        self.assertEqual([o["execution_input"]["version"] for o in ops],[1,2])
        self.assertEqual((self.count(),task["usage"]["known_calls"]),(2,5))

    def test_worker_crash_after_submission_no_duplicate(self):
        self.before_test()
        def crash(): raise Crash()
        with self.assertRaises(Crash): self.drive(after_submit=crash)
        op=self.task()["operations"][-1]
        self.assertEqual((op["state"],self.count()),("dispatching",1))
        execution_id=self.journal.lookup(op["operation_id"])["execution_id"]
        self.pump(); self.expire(); self.drive("replacement")
        self.assertEqual(self.task()["operations"][-1]["execution_id"],execution_id)
        self.assertEqual(self.count(),1)
        self.run_all(); self.assertEqual(self.count(),2)

    def test_unknown_before_acceptance_is_not_replayed(self):
        self.before_test()
        lease=self.store.claim("old",30)
        self.store.prepare_next(lease,"running")
        self.expire(); self.drive("new")
        self.assertEqual((self.task()["state"],self.task()["operations"][-1]["state"],self.count()),(PARKED,"unknown",0))
        self.assertFalse(self.drive())

    def test_executor_restart_running_unknown(self):
        self.before_test(); self.drive()
        self.journal.claim()
        self.journal.recover_running()
        self.due(); self.drive()
        self.assertEqual(self.task()["state"],PARKED)
        self.assertEqual(self.journal.lookup(self.task()["operations"][-1]["operation_id"])["state"],"unknown")
        with self.assertRaises(ValueError):
            self.store.abort_parked(self.rid,self.task()["epoch"],"not confirmed")
        self.assertIsNone(self.journal.claim())

    def test_cancel_pending_job(self):
        self.before_test(); self.drive()
        oid=self.task()["operations"][-1]["operation_id"]
        self.store.cancel(self.rid); self.due(); self.drive()
        self.assertEqual(self.task()["state"],"canceled")
        self.assertEqual(self.journal.lookup(oid)["state"],"canceled")
        self.assertIsNone(self.journal.claim())
        self.assertEqual(self.task()["workspace"]["files"][0]["content"],SEED_CONTENT)

    def test_cancel_preserves_completed_execution(self):
        self.before_test(); self.drive()
        self.pump()
        self.store.cancel(self.rid); self.due(); self.drive()
        self.assertEqual(self.task()["state"],"canceled")
        self.assertEqual(json.loads(self.task()["operations"][-1]["output"])["status"],"failed")

    def test_version_conflict_never_dispatches(self):
        class WrongVersion(ExecutionScriptedModel):
            def complete(self,phase,history,settle):
                settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
                if phase=="first_model":
                    return _batch(_call("wrong",TEST_TOOL,expected_version=2))
                return _answer("observed version conflict")
        self.model=WrongVersion(); self.run_all()
        self.assertEqual(self.count(),0)
        self.assertEqual(json.loads(self.task()["operations"][0]["output"])["status"],"version_conflict")

    def test_mixed_remote_batch_rejected(self):
        class Mixed(ExecutionScriptedModel):
            def complete(self,phase,history,settle):
                settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
                return _batch(_call("a",TEST_TOOL,expected_version=1),_call("b","workspace_read",path="src/calculator.py"))
        self.model=Mixed(); self.drive()
        self.assertEqual((self.task()["state"],self.task()["operations"],self.count()),(PARKED,[],0))

    def test_receipt_mismatch_parks_and_stale_lease_fenced(self):
        self.before_test()
        lease=self.store.claim("old",30)
        oid,sha,payload,_=self.store.prepare_next(lease,"running")
        obs=self.journal.submit(oid,sha,payload)
        self.expire()
        new=self.store.claim("new",30)
        self.store.prepare_next(new,"running")
        with self.assertRaises(LostLease):
            self.store.observe_execution(lease,oid,sha,payload,obs)
        obs["digest"]="wrong"
        self.store.observe_execution(new,oid,sha,payload,obs)
        self.assertEqual(self.task()["state"],PARKED)

    def test_journal_identity_conflict(self):
        with tempfile.TemporaryDirectory() as directory,closing(Journal(directory,True)) as different:
            with self.assertRaises(ValueError):
                step(self.store,self.model,different,"wrong")
        self.assertEqual(self.task()["state"],"queued")
