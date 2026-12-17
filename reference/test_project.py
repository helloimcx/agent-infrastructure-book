"""Real PostgreSQL, independent journal, actual subprocess and HTTP model tests."""
import copy
import json
import os
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

from psycopg import sql,errors
from persistent_runtime import LostLease
from pg_store import open_db
from unified_store import PARKED
from workspace_store import FIXED_CONTENT
from workspace_worker import _batch,_call,_answer
from workspace_tools import content_digest
from project_manifest import SOURCE_A,SOURCE_B,REPORT
from project_journal import ProjectJournal
from project_runner import run_project
from project_store import ProjectProfile,ProjectStore,initialize_project,TEST_TOOL
from project_worker import ProjectScriptedModel,ProjectChatModel,step


class Crash(BaseException): pass


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.dsn=os.environ["AGENT_PG_DSN"]
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.directory=temp.name
        self.journal=ProjectJournal(self.directory,True);self.addCleanup(self.journal.close)
        self.setup_project(ProjectProfile(provider_ref="project:"+self.journal.identity))

    def setup_project(self,profile):
        self.profile=profile
        self.schema="project_test_"+uuid.uuid4().hex
        initialize_project(self.dsn,profile,self.schema)
        self.addCleanup(self.drop,self.schema)
        self.store=ProjectStore(self.dsn,profile,self.schema);self.addCleanup(self.store.close)
        self.rid=self.store.submit_task("key","repair two modules")[0]
        self.model=ProjectScriptedModel()

    def drop(self,schema):
        with closing(open_db(self.dsn,"public")) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def task(self): return self.store.task(self.rid)
    def files(self): return {f["path"]:f for f in self.task()["workspace"]["files"]}
    def drive(self,worker="a",**kw): return step(self.store,self.model,self.journal,worker,**kw)
    def due(self):
        self.store.db.execute("UPDATE checkpoints SET available_at=clock_timestamp() WHERE run_id=%s",(self.rid,))
        self.store.db.execute("UPDATE harness_operations SET available_at=clock_timestamp() WHERE run_id=%s",(self.rid,))
    def expire(self):
        self.store.db.execute("UPDATE runs SET expiry=clock_timestamp()-interval '1 second' WHERE id=%s",(self.rid,))
    def pump(self):
        with closing(ProjectJournal(self.directory)) as runner:
            job=runner.claim()
            if job:
                oid,payload=job
                runner.finish(oid,run_project(payload,lambda:runner.canceled(oid),lambda log:runner.log(oid,log)))
    def before_test(self):
        for _ in range(5): self.drive()
        self.assertEqual((self.task()["operations"][-1]["tool_name"],self.task()["operations"][-1]["state"]),(TEST_TOOL,"planned"))
    def run_all(self):
        for _ in range(50):
            if self.task()["state"] in ("succeeded","failed","canceled",PARKED):
                return
            self.pump();self.due();self.assertTrue(self.drive())
        self.fail("run not complete")
    def count(self): return self.journal.db.execute("SELECT count(*) FROM jobs").fetchone()[0]
    def reports(self):
        return self.store.db.execute("SELECT version,content FROM workspace_revisions WHERE run_id=%s AND path=%s ORDER BY version",(self.rid,REPORT)).fetchall()

    def test_real_multi_file_repair_and_two_report_versions(self):
        initial=self.task()["workspace"]["manifest_id"]
        self.before_test();self.drive();self.pump();self.due()
        with closing(ProjectStore(self.dsn,self.profile,self.schema)) as other:
            self.assertTrue(step(other,self.model,self.journal,"replacement"))
        self.run_all()
        task=self.task();files=self.files()
        self.assertEqual((task["state"],files[SOURCE_A]["version"],files[SOURCE_A]["content"],files[SOURCE_B]["version"]),
                         ("succeeded",2,FIXED_CONTENT,1))
        self.assertEqual([json.loads(content)["status"] for _,content in self.reports()],["failed","passed"])
        ops=[o for o in task["operations"] if o["tool_name"]==TEST_TOOL]
        outputs=[json.loads(o["output"]) for o in ops]
        self.assertEqual([r["status"] for r in outputs],["failed","passed"])
        self.assertEqual([r["artifact_import"]["version"] for r in outputs],[1,2])
        self.assertEqual(ops[0]["execution_input"]["manifest_id"],initial)
        self.assertEqual(outputs[-1]["manifest_id"],ops[-1]["execution_input"]["manifest_id"])
        self.assertNotEqual(task["workspace"]["manifest_id"],outputs[-1]["manifest_id"])
        self.assertEqual(files[REPORT]["sha256"],outputs[-1]["artifact"]["sha256"])
        self.assertEqual((self.count(),task["usage"]["known_calls"]),(2,6))

    def test_stale_manifest_conflict_without_dispatch(self):
        class Wrong(ProjectScriptedModel):
            def complete(self,phase,history,settle):
                settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
                return _batch(_call("wrong",TEST_TOOL,expected_manifest_id="0"*64)) if phase=="first_model" else _answer("conflict")
        self.model=Wrong();self.run_all()
        self.assertEqual(json.loads(self.task()["operations"][0]["output"])["status"],"manifest_conflict")
        self.assertEqual(self.count(),0)

    def test_crash_after_submit_and_artifact_commit_failure(self):
        self.before_test()
        def crash(): raise Crash()
        with self.assertRaises(Crash): self.drive(after_submit=crash)
        self.assertEqual(self.count(),1);self.pump();self.expire()
        self.store.db.execute("ALTER TABLE run_events ADD CONSTRAINT inject_commit CHECK(kind <> 'remote_completed') NOT VALID")
        with self.assertRaises(errors.CheckViolation): self.drive("replacement")
        self.assertEqual(self.reports(),[])
        self.store.db.execute("ALTER TABLE run_events DROP CONSTRAINT inject_commit")
        self.expire();self.drive("replacement2")
        self.assertEqual(len(self.reports()),1);self.assertEqual(self.count(),1)
        self.run_all();self.assertEqual(len(self.reports()),2)

    def test_manifest_changed_during_execution_report_not_imported(self):
        self.before_test();self.drive();self.pump()
        content="def add(a,b): return a+b\n"
        # Fault injection bypassing the normal Run-owned mutation path.
        self.store.db.execute("INSERT INTO workspace_revisions(run_id,path,version,sha256,content) VALUES(%s,%s,2,%s,%s)",
                              (self.rid,SOURCE_B,content_digest(content),content))
        self.due();self.drive()
        output=json.loads(self.task()["operations"][-1]["output"])
        self.assertEqual(output["status"],"failed")
        self.assertEqual(output["artifact_import"]["error"],"manifest_conflict")
        self.assertEqual(self.reports(),[])

    def test_tampered_receipt_parks_before_import(self):
        self.before_test()
        lease=self.store.claim("old",30)
        oid,sha,payload,_=self.store.prepare_next(lease,"running")
        self.journal.submit(oid,sha,payload);self.pump()
        obs=self.journal.lookup(oid)
        obs["result"]["artifact"]["path"]=SOURCE_A
        self.store.observe_execution(lease,oid,sha,payload,obs)
        self.assertEqual(self.task()["state"],PARKED)
        self.assertEqual(self.reports(),[])
        with self.assertRaises(ValueError): self.store.abort_parked(self.rid,self.task()["epoch"],"unconfirmed")

    def test_stale_lease_cannot_import(self):
        self.before_test()
        lease=self.store.claim("old",30)
        oid,sha,payload,_=self.store.prepare_next(lease,"running")
        self.journal.submit(oid,sha,payload);self.pump();self.expire()
        self.drive("replacement")
        with self.assertRaises(LostLease):
            self.store.observe_execution(lease,oid,sha,payload,self.journal.lookup(oid))
        self.assertEqual(len(self.reports()),1)

    def test_cancel_completed_receipt_keeps_evidence_but_no_import(self):
        self.before_test();self.drive();self.pump()
        self.store.cancel(self.rid);self.due();self.drive()
        self.assertEqual(self.task()["state"],"canceled")
        result=json.loads(self.task()["operations"][-1]["output"])
        self.assertEqual(result["status"],"failed");self.assertEqual(result["artifact_import"]["error"],"run_canceled")
        self.assertEqual(self.reports(),[])

    def test_report_path_and_prefix_reserved(self):
        class Write(ProjectScriptedModel):
            def complete(self,phase,history,settle):
                settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
                if phase=="first_model":
                    return _batch(_call("fake","workspace_write",path=REPORT,expected_version=0,content="forged"),
                                  _call("prefix","workspace_write",path="reports",expected_version=0,content="x"),
                                  _call("collision","workspace_write",path="src",expected_version=0,content="x"))
                return _answer("rejected")
        self.model=Write();self.run_all()
        self.assertEqual([json.loads(o["output"])["error"] for o in self.task()["operations"]],
                         ["reserved_artifact_path","reserved_artifact_path","path_collision"])
        self.assertEqual(set(self.files()),{SOURCE_A,SOURCE_B})

    def test_chat_http_fixture_registry_and_manifest_result(self):
        requests=[]
        replies=[
            {"id":"r1","usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5},
             "choices":[{"finish_reason":"tool_calls","message":{"role":"assistant","content":None,
                         "tool_calls":[_call("manifest","workspace_manifest")]}}]},
            {"id":"r2","usage":{"prompt_tokens":4,"completion_tokens":2,"total_tokens":6},
             "choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"observed manifest"}}]}]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                body=json.dumps(replies.pop(0)).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(thread.join,5);self.addCleanup(server.shutdown)
        profile=ProjectProfile(provider_ref="project:"+self.journal.identity,mode="chat",
            base_url="http://127.0.0.1:%d/v1"%server.server_port,model="fixture",credential_ref="test")
        self.setup_project(profile)
        self.model=ProjectChatModel(profile.base_url,"fixture-key",profile.model)
        self.run_all()
        self.assertEqual(self.task()["state"],"succeeded")
        self.assertEqual(self.task()["usage"]["reported_total_tokens"],11)
        self.assertIn(TEST_TOOL,{t["function"]["name"] for t in requests[0]["tools"]})
        result=json.loads(requests[1]["messages"][-1]["content"])
        self.assertEqual(result["manifest_id"],self.task()["workspace"]["manifest_id"])
        self.assertEqual(len(result["files"]),2)
