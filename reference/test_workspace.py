"""Real PostgreSQL tests for versioned Workspace and transactional tool execution."""
import json
import os
import threading
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from psycopg import sql, errors
from persistent_runtime import LostLease
from pg_store import open_db
from unified_store import PARKED
from workspace_store import WorkspaceProfile, WorkspaceStore, initialize_workspace, SEED_PATH, SEED_CONTENT, FIXED_CONTENT
from workspace_worker import WorkspaceScriptedModel, WorkspaceChatModel, step, _batch, _call, _answer


class Crash(BaseException): pass


def known(settle):
    settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"]
        self.setup_workspace(WorkspaceProfile())

    def setup_workspace(self,profile):
        self.profile=profile
        self.schema="workspace_test_"+uuid.uuid4().hex
        initialize_workspace(self.dsn,profile,self.schema)
        self.addCleanup(self.drop,self.schema)
        self.store=WorkspaceStore(self.dsn,profile,self.schema)
        self.addCleanup(self.store.close)
        self.rid=self.store.submit_task("key","repair demo calculator")[0]
        self.model=WorkspaceScriptedModel()

    def drop(self,schema):
        with closing(open_db(self.dsn,"public")) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def task(self): return self.store.task(self.rid)
    def file(self): return self.task()["workspace"]["files"][0]
    def run_step(self,worker="a",**kw): return step(self.store,self.model,None,worker,**kw)
    def expire(self): self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 second' WHERE id=%s",(self.rid,))
    def revisions(self): return self.store.db.execute("SELECT version,content FROM workspace_revisions WHERE run_id=%s ORDER BY path,version",(self.rid,)).fetchall()
    def before_write(self):
        self.run_step(); self.run_step(); self.run_step()
        self.assertEqual(self.task()["phase"],"tool")
        self.assertEqual(self.file()["version"],1)
    def run_all(self):
        for _ in range(30):
            if self.task()["state"] in ("succeeded","failed","canceled",PARKED):
                return
            self.assertTrue(self.run_step())
        self.fail("run did not finish")

    def test_scripted_repair_across_workers(self):
        self.before_write()
        with closing(WorkspaceStore(self.dsn,self.profile,self.schema)) as other:
            self.assertTrue(step(other,self.model,None,"replacement"))
        self.run_all()
        task=self.task()
        self.assertEqual((task["state"],self.file()["version"],self.file()["content"]),("succeeded",2,FIXED_CONTENT))
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT),(2,FIXED_CONTENT)])
        self.assertEqual([o["tool_name"] for o in task["operations"]],
                         ["workspace_read","workspace_write","workspace_check_python","workspace_read"])
        self.assertTrue(all(o["state"]=="completed" for o in task["operations"]))
        self.assertEqual(task["usage"]["known_calls"],4)
        self.assertIn("No code was executed",task["result"])
        self.assertEqual([e[0] for e in self.store.events(self.rid)],list(range(1,task["seq"]+1)))

    def test_crash_after_effect_rolls_back_entire_transaction(self):
        self.before_write()
        def crash(): raise Crash()
        with self.assertRaises(Crash): self.run_step(after_effect=crash)
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT)])
        self.assertEqual(self.task()["operations"][-1]["state"],"planned")
        self.expire()
        self.run_step("replacement")
        self.run_all()
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT),(2,FIXED_CONTENT)])
        self.assertEqual(self.task()["state"],"succeeded")

    def test_event_failure_rolls_back_file_and_operation(self):
        self.before_write()
        self.store.db.execute("ALTER TABLE run_events ADD CONSTRAINT fail_commit CHECK(kind <> 'workspace_tool_committed') NOT VALID")
        with self.assertRaises(errors.CheckViolation): self.run_step()
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT)])
        self.assertEqual(self.task()["operations"][-1]["state"],"planned")
        self.store.db.execute("ALTER TABLE run_events DROP CONSTRAINT fail_commit")
        self.expire(); self.run_step("replacement")
        self.assertEqual(self.file()["version"],2)

    def test_stale_lease_cannot_write(self):
        self.before_write()
        lease=self.store.claim("old",30)
        self.expire()
        with closing(WorkspaceStore(self.dsn,self.profile,self.schema)) as other:
            self.assertTrue(step(other,self.model,None,"new"))
        with self.assertRaises(LostLease):
            self.store.execute_local(lease,"running")
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT),(2,FIXED_CONTENT)])

    def test_same_batch_compare_and_swap_conflict(self):
        class TwoWrites(WorkspaceScriptedModel):
            def complete(self,phase,history,settle):
                known(settle)
                if phase=="first_model":
                    return _batch(_call("a","workspace_write",path=SEED_PATH,expected_version=1,content="x=1\n"),
                                  _call("b","workspace_write",path=SEED_PATH,expected_version=1,content="x=2\n"))
                self.results=[json.loads(m["content"]) for m in history if m["role"]=="tool"]
                return _answer("observed both results")
        self.model=TwoWrites(); self.run_all()
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT),(2,"x=1\n")])
        self.assertTrue(self.model.results[0]["ok"])
        self.assertEqual(self.model.results[1]["error"],"version_conflict")
        self.assertEqual(self.model.results[1]["current_version"],2)

    def test_historical_read_and_create(self):
        class Edit(WorkspaceScriptedModel):
            def complete(self,phase,history,settle):
                known(settle)
                rounds=sum(m["role"]=="assistant" for m in history)
                if rounds==0:
                    return _batch(_call("a","workspace_write",path=SEED_PATH,expected_version=1,content=FIXED_CONTENT),
                                  _call("b","workspace_write",path="notes.md",expected_version=0,content="done"))
                if rounds==1:
                    return _batch(_call("old","workspace_read",path=SEED_PATH,version=1),
                                  _call("new","workspace_read",path=SEED_PATH))
                self.results=[json.loads(m["content"]) for m in history if m["role"]=="tool"]
                return _answer("observed old and new")
        self.model=Edit(); self.run_all()
        self.assertEqual(len(self.task()["workspace"]["files"]),2)
        self.assertEqual([r["content"] for r in self.model.results[-2:]],[SEED_CONTENT,FIXED_CONTENT])

    def test_idempotent_submit_and_run_isolation(self):
        second,created=self.store.submit_task("second","other run",True)
        self.assertTrue(created)
        self.assertEqual(self.store.submit_task("key","repair demo calculator"),(self.rid,False))
        self.run_all()
        self.assertEqual(self.store.task(second)["state"],"waiting_approval")
        self.assertEqual(self.store.task(second)["workspace"]["files"][0]["content"],SEED_CONTENT)
        self.assertEqual(self.file()["content"],FIXED_CONTENT)

    def test_invalid_tool_or_path_parks_before_effect(self):
        class Malicious(WorkspaceScriptedModel):
            def complete(self,phase,history,settle):
                known(settle)
                return _batch(_call("bad","workspace_write",path="../outside.py",expected_version=0,content="bad"))
        self.model=Malicious(); self.run_step()
        self.assertEqual(self.task()["state"],PARKED)
        self.assertEqual(self.task()["operations"],[])
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT)])

    def test_corrupt_binding_parks(self):
        self.before_write()
        self.store.db.execute("UPDATE harness_operations SET digest='wrong' WHERE run_id=%s AND state='planned'",(self.rid,))
        self.run_step()
        self.assertEqual(self.task()["state"],PARKED)
        self.assertEqual(self.task()["operations"][-1]["state"],"unknown")
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT)])

    def test_cancel_preserves_committed_revisions(self):
        self.before_write(); self.run_step()
        self.store.cancel(self.rid)
        self.assertEqual((self.task()["state"],self.file()["version"]),("canceled",2))
        self.assertFalse(self.run_step())

    def test_operator_abort_epoch_guard_and_audit(self):
        self.before_write(); self.run_step()
        class Invalid(WorkspaceScriptedModel):
            def complete(self,phase,history,settle):
                known(settle)
                return _batch(_call("bad","shell",command="invalid"))
        self.model=Invalid(); self.run_step()
        task=self.task()
        self.assertEqual(task["state"],PARKED)
        with self.assertRaises(ValueError):
            self.store.abort_parked(self.rid,task["epoch"]+1,"reviewed")
        self.assertTrue(self.store.abort_parked(self.rid,task["epoch"],"reviewed"))
        self.assertFalse(self.store.abort_parked(self.rid,task["epoch"],"reviewed"))
        resolved=self.task()
        self.assertEqual((resolved["state"],resolved["reconciliation"]["reason"]),("canceled","reviewed"))
        self.assertEqual(resolved["usage"],task["usage"])
        self.assertEqual(self.file()["version"],2)
        self.assertFalse(self.run_step())

    def test_budget_prevents_unreturnable_write(self):
        self.setup_workspace(replace(self.profile,max_calls=2))
        self.before_write_attempt()
        self.assertEqual(self.task()["state"],"failed")
        self.assertEqual(self.revisions(),[(1,SEED_CONTENT)])
        self.assertEqual(len(self.task()["operations"]),1)

    def before_write_attempt(self):
        self.run_step(); self.run_step(); self.run_step()

    def test_chat_http_fixture_receives_registry_and_observed_result(self):
        requests=[]
        replies=[
            {"id":"r1","usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5},
             "choices":[{"finish_reason":"tool_calls","message":{"role":"assistant","content":None,
                         "tool_calls":[_call("read1","workspace_read",path=SEED_PATH)]}}]},
            {"id":"r2","usage":{"prompt_tokens":4,"completion_tokens":2,"total_tokens":6},
             "choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"observed seed"}}]},
        ]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                body=json.dumps(replies.pop(0)).encode()
                self.send_response(200); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close); self.addCleanup(thread.join,5); self.addCleanup(server.shutdown)
        profile=WorkspaceProfile(mode="chat",base_url="http://127.0.0.1:%d/v1"%server.server_port,model="fixture",credential_ref="test")
        self.setup_workspace(profile)
        self.model=WorkspaceChatModel(profile.base_url,"fixture-key",profile.model)
        self.run_all()
        self.assertEqual(self.task()["state"],"succeeded")
        self.assertEqual(self.task()["usage"]["reported_total_tokens"],11)
        self.assertEqual({t["function"]["name"] for t in requests[0]["tools"]},
                         {"workspace_read","workspace_write","workspace_check_python"})
        self.assertEqual(json.loads(requests[1]["messages"][-1]["content"])["content"],SEED_CONTENT)
        self.assertEqual(requests[1]["messages"][-1]["tool_call_id"],"read1")
