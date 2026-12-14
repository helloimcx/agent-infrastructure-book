"""Real PostgreSQL tests; local model HTTP fixture and simulated remote provider."""
import json
import os
import threading
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.request import Request,urlopen

from psycopg import sql, errors
from agent_server import make_server
from persistent_runtime import LostLease
from unified_store import Profile, UnifiedStore, PgFixture, initialize_unified, DIGEST, PARKED
from unified_worker import ScriptedModel, ChatModel, step
from pg_store import open_db

class Crash(BaseException): pass

class UnifiedTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"]
        self.profile=Profile()
        self.schema="unified_test_"+uuid.uuid4().hex
        self.setup_store(self.profile)

    def setup_store(self,profile):
        initialize_unified(self.dsn,profile,self.schema)
        self.addCleanup(self.drop,self.schema)
        self.store=UnifiedStore(self.dsn,profile,self.schema)
        self.addCleanup(self.store.close)
        self.provider=PgFixture(self.dsn,self.schema,duration=60)
        self.addCleanup(self.provider.close)
        self.rid=self.store.submit_task("key","inspect environment")[0]
        self.model=ScriptedModel()

    def drop(self,schema):
        with closing(open_db(self.dsn,"public")) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def advance(self):
        self.store.db.execute("UPDATE checkpoints SET available_at=clock_timestamp() WHERE run_id=%s",(self.rid,))
        self.provider.db.execute("UPDATE fixture_executions SET ready_at=clock_timestamp()-interval '1 second'")

    def expire(self):
        self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 second' WHERE id=%s",(self.rid,))

    def task(self): return self.store.task(self.rid)
    def run_step(self,worker="a",**kw): return step(self.store,self.model,self.provider,worker,**kw)
    def count(self): return self.provider.db.execute("SELECT count(*) FROM fixture_executions").fetchone()[0]

    def test_complete_across_workers_and_checkpoint(self):
        self.assertTrue(self.run_step("a"))
        self.assertEqual((self.task()["phase"],self.task()["operation_state"]),("tool","planned"))
        with closing(UnifiedStore(self.dsn,self.profile,self.schema)) as other:
            self.assertTrue(step(other,self.model,self.provider,"b"))
            self.assertEqual(other.task(self.rid)["state"],"waiting_remote")
            self.assertFalse(step(other,self.model,self.provider,"c"))
        self.advance()
        self.run_step("c")
        self.assertEqual(self.task()["phase"],"final_model")
        self.run_step("d")
        task=self.task()
        self.assertEqual((task["state"],task["result"],self.count()),("succeeded","Probe result: sandbox-ok",1))
        self.assertEqual(task["usage"]["known_calls"],2)
        self.assertEqual(task["usage"]["unapplied_calls"],0)
        seq=[e[0] for e in self.store.events(self.rid)]
        self.assertEqual(seq,list(range(1,len(seq)+1)))

    def test_remote_crash_after_commit_reuses_operation(self):
        self.run_step()
        def crash(): raise Crash()
        with self.assertRaises(Crash): self.run_step(after_dispatch=crash)
        self.assertEqual((self.task()["operation_state"],self.count()),("dispatching",1))
        self.expire()
        self.advance()
        self.run_step("replacement")
        self.run_step("final")
        self.assertEqual((self.task()["state"],self.count()),("succeeded",1))

    def test_unknown_dispatch_is_parked_not_restarted(self):
        self.run_step()
        lease=self.store.claim("old",30)
        self.store.prepare(lease,"running")
        self.expire()
        self.run_step("replacement")
        self.assertEqual((self.task()["state"],self.count()),(PARKED,0))
        self.assertFalse(self.run_step())

    def test_known_unapplied_model_response_not_replayed(self):
        class CrashModel(ScriptedModel):
            def complete(self,phase,history,settle):
                settle("lost",{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5})
                raise Crash()
        with self.assertRaises(Crash): step(self.store,CrashModel(),self.provider,"old")
        self.expire()
        self.run_step("replacement")
        self.assertEqual((self.task()["state"],self.task()["usage"]["known_calls"],self.count()),(PARKED,1,0))

    def test_late_usage_and_stale_commit(self):
        lease=self.store.claim("old",30)
        req=self.store.reserve(lease)
        self.expire()
        self.run_step("replacement")
        self.store.settle(req,"late",{"prompt_tokens":1,"completion_tokens":2,"total_tokens":3})
        self.assertEqual(self.task()["usage"]["reported_total_tokens"],3)
        self.assertEqual(self.task()["state"],PARKED)
        with self.assertRaises(LostLease):
            self.store.model_committed(lease,req,"first_model",[],{})

    def test_cancel_planned_never_dispatches(self):
        self.run_step()
        self.store.cancel(self.rid)
        self.assertEqual((self.task()["state"],self.task()["operation_state"],self.count()),("canceled","canceled",0))

    def test_cancel_running_requires_confirmation(self):
        self.run_step()
        self.run_step()
        self.store.cancel(self.rid)
        self.assertEqual(self.task()["state"],"cancel_requested")
        self.run_step("cancel")
        self.assertEqual((self.task()["state"],self.task()["operation_state"]),("canceled","canceled"))

    def test_completed_tool_preserved_after_cancel(self):
        self.run_step()
        self.run_step()
        self.store.cancel(self.rid)
        self.advance()
        self.run_step()
        self.assertEqual((self.task()["state"],self.task()["operation_state"],self.task()["tool_result"]),
                         ("canceled","completed","sandbox-ok"))
        self.assertEqual(self.task()["usage"]["known_calls"],1)

    def test_profile_mismatch_and_atomic_tool_intent(self):
        with self.assertRaises(ValueError):
            UnifiedStore(self.dsn,replace(self.profile,max_calls=3),self.schema)
        self.store.db.execute("ALTER TABLE run_events ADD CONSTRAINT injected CHECK(kind <> 'model_committed')")
        with self.assertRaises(errors.CheckViolation): self.run_step()
        self.assertEqual(self.task()["phase"],"first_model")
        self.assertNotIn("operation_id",self.task())
        self.assertEqual(self.task()["usage"]["unapplied_calls"],1)

    def test_http_model_roundtrip_and_api_projection(self):
        requests=[]
        replies=[
            {"id":"r1","usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5},"choices":[{"finish_reason":"tool_calls","message":{"role":"assistant","content":None,"tool_calls":[{"id":"call1","type":"function","function":{"name":"sandbox_probe","arguments":"{}"}}]}}]},
            {"id":"r2","usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7},"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"observed sandbox"}}]}
        ]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                body=json.dumps(replies.pop(0)).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join,5)
        self.addCleanup(server.shutdown)
        # A second isolated schema binds the actual HTTP model configuration.
        self.schema="unified_test_"+uuid.uuid4().hex
        profile=Profile(mode="chat",base_url="http://127.0.0.1:%d/v1"%server.server_port,
                        model="fixture",credential_ref="test")
        self.setup_store(profile)
        self.model=ChatModel(profile.base_url,"fixture-key",profile.model)
        self.run_step()
        self.run_step()
        self.advance()
        self.run_step()
        self.run_step()
        self.assertEqual(requests[1]["messages"][-1],{"role":"tool","tool_call_id":"call1","content":"sandbox-ok"})
        self.assertEqual(self.task()["usage"]["reported_total_tokens"],12)
        api=make_server(self.dsn,"token",0,store_factory=lambda dsn:UnifiedStore(dsn,profile,self.schema))
        t=threading.Thread(target=api.serve_forever,daemon=True)
        t.start()
        try:
            base="http://127.0.0.1:%d/runs/%s"%(api.server_port,self.rid)
            with urlopen(Request(base,headers={"Authorization":"Bearer token"}),timeout=5) as resp:
                task=json.load(resp)
            self.assertEqual((task["state"],task["result"]),("succeeded","observed sandbox"))
            self.assertEqual(task["model_profile"],profile.version)
        finally:
            api.shutdown()
            t.join(timeout=5)
            api.server_close()

    def test_unknown_usage_blocks_tool_and_next_model(self):
        class MissingUsage(ScriptedModel):
            def complete(self,phase,history,settle):
                return super().complete(phase,history,lambda *_:None)
        step(self.store,MissingUsage(),self.provider,"a")
        self.assertEqual((self.task()["state"],self.task()["usage"]["unknown_calls"],self.count()),(PARKED,1,0))
