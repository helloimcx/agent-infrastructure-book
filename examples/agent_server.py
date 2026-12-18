"""Loopback-only teaching Agent Server. No shell, external model or network tools."""
import argparse
import hmac
import hashlib
import json
import os
import threading
import time
import uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from minimal_harness import Call, Harness, Reply
from persistent_runtime import LostLease, RuntimeStore

MAX_BODY = 16384
MAX_GOAL = 4096

class QuotaExceeded(ValueError):
    pass


class Conflict(ValueError):
    pass

TERMINAL = {"succeeded", "failed", "canceled"}

class AgentStore(RuntimeStore):
    store_mode = "pure"

    def __init__(self, path, clock=time.time):
        super().__init__(path, clock)
        try:
            with self.transaction():
                self.db.execute("CREATE TABLE IF NOT EXISTS agent_store_mode (id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL)")
                row = self.db.execute("SELECT mode FROM agent_store_mode WHERE id=1").fetchone()
                if row is None:
                    # Old populated databases belong to the pure-computation demo.
                    existing = self.db.execute("SELECT 1 FROM runs LIMIT 1").fetchone()
                    if existing and self.store_mode != "pure":
                        raise ValueError("use a new remote demo database")
                    self.db.execute("INSERT INTO agent_store_mode VALUES (1,?)",(self.store_mode,))
                elif row[0] != self.store_mode:
                    raise ValueError("incompatible agent database mode")
        except BaseException:
            self.close()
            raise
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests (
            run_id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL,
            goal TEXT NOT NULL, result TEXT)""")

        self.db.execute("""CREATE TABLE IF NOT EXISTS approvals (
            run_id TEXT PRIMARY KEY, approval_id TEXT UNIQUE NOT NULL,
            goal_digest TEXT NOT NULL, decision TEXT NOT NULL)""")

    def submit_task(self, key, goal, require_approval=False):
        with self.transaction():
            row = self.db.execute(
                "SELECT run_id,goal FROM requests WHERE request_key=?", (key,)).fetchone()
            if row:
                gated = self.db.execute("SELECT 1 FROM approvals WHERE run_id=?", (row[0],)).fetchone() is not None
                if row[1] != goal or gated != require_approval:
                    raise Conflict("idempotency key reused with different goal")
                return row[0], False
            run_id = uuid.uuid4().hex
            state = "waiting_approval" if require_approval else "queued"
            self.db.execute("INSERT INTO runs(id,state) VALUES (?,?)", (run_id,state))
            self.db.execute("INSERT INTO requests(run_id,request_key,goal) VALUES (?,?,?)",
                            (run_id,key,goal))
            if require_approval:
                self.db.execute("INSERT INTO approvals VALUES (?,?,?,'pending')",
                    (run_id,uuid.uuid4().hex,hashlib.sha256(goal.encode()).hexdigest()))
            self._event(run_id,state,0)
            return run_id, True

    def decide(self, run_id, approval_id, approve):
        decision = "approved" if approve else "denied"
        with self.transaction():
            row = self.db.execute("""SELECT r.state,r.epoch,a.approval_id,a.goal_digest,a.decision,q.goal
                FROM runs r JOIN approvals a ON r.id=a.run_id JOIN requests q ON r.id=q.run_id
                WHERE r.id=?""",(run_id,)).fetchone()
            if row is None or row[2]!=approval_id or row[3]!=hashlib.sha256(row[5].encode()).hexdigest():
                raise Conflict("approval mismatch")
            if row[4]==decision:
                return
            if row[0]!="waiting_approval" or row[4]!="pending":
                raise Conflict("approval no longer pending")
            state = "queued" if approve else "canceled"
            self.db.execute("UPDATE approvals SET decision=? WHERE run_id=?", (decision,run_id))
            self.db.execute("UPDATE runs SET state=? WHERE id=?", (state,run_id))
            self._event(run_id,decision,row[1])

    def cancel(self, run_id):
        with self.transaction():
            state,epoch = self.db.execute("SELECT state,epoch FROM runs WHERE id=?", (run_id,)).fetchone()
            if state in TERMINAL or state=="cancel_requested":
                return
            next_state = "cancel_requested" if state=="running" else "canceled"
            self.db.execute("UPDATE runs SET state=? WHERE id=?", (next_state,run_id))
            self._event(run_id,next_state,epoch)

    def acknowledge_cancel(self, lease):
        with self.transaction():
            row = self.db.execute("""SELECT 1 FROM runs WHERE id=? AND state='cancel_requested'
                AND worker=? AND epoch=? AND expiry>?""",
                (lease.run_id,lease.worker,lease.epoch,self.clock())).fetchone()
            if row:
                self.db.execute("UPDATE runs SET state='canceled',worker=NULL,expiry=NULL WHERE id=?", (lease.run_id,))
                self._event(lease.run_id,"canceled",lease.epoch)

    def reap_canceled(self):
        # Safe only for this demo's pure computation, not external effects.
        with self.transaction():
            rows = self.db.execute("SELECT id,epoch FROM runs WHERE state='cancel_requested' AND expiry<=?",
                (self.clock(),)).fetchall()
            for run_id,epoch in rows:
                self.db.execute("UPDATE runs SET state='canceled',worker=NULL,expiry=NULL WHERE id=?", (run_id,))
                self._event(run_id,"canceled",epoch)

    def fail_task(self, lease):
        with self.transaction():
            self._owned(lease,self.clock())
            self.db.execute("UPDATE runs SET state='failed',worker=NULL,expiry=NULL WHERE id=?", (lease.run_id,))
            self._event(lease.run_id,"failed",lease.epoch)

    def task(self, run_id):
        row = self.db.execute("""SELECT r.id,r.state,r.epoch,r.seq,q.result
            FROM runs r JOIN requests q ON r.id=q.run_id WHERE r.id=?""",
            (run_id,)).fetchone()
        if row is None:
            return None
        task = dict(zip(("run_id","state","epoch","seq","result"),row))
        approval = self.db.execute("SELECT approval_id,decision FROM approvals WHERE run_id=?", (run_id,)).fetchone()
        if approval:
            task["approval_id"],task["decision"] = approval
        return task

    def goal(self, run_id):
        return self.db.execute("SELECT goal FROM requests WHERE run_id=?", (run_id,)).fetchone()[0]

    def finish_task(self, lease, result):
        with self.transaction():
            self._owned(lease, self.clock())
            self.db.execute("UPDATE requests SET result=? WHERE run_id=?", (result,lease.run_id))
            self.db.execute("""UPDATE runs SET state='succeeded',worker=NULL,expiry=NULL
                WHERE id=?""", (lease.run_id,))
            self._event(lease.run_id,"succeeded",lease.epoch)

def run_once(path, worker, clock=time.time, ttl=30, model_adapter=None, store_factory=AgentStore):
    with closing(store_factory(path, clock)) as store:
        store.reap_canceled()
        lease = store.claim(worker,ttl)
        if lease is None:
            return False
        try:
            goal = store.goal(lease.run_id)
            store.append(lease,"analysis_started")
            # Pure deterministic operation: safe to repeat on takeover.
            def model(messages):
                if messages[-1]["role"] == "tool":
                    return Reply(messages[-1]["result"])
                return Reply(calls=(Call("analyze", {"text": goal}),))
            def analyze(args):
                return "words=" + str(len(args["text"].split()))
            def guarded_model(messages):
                store.renew(lease,ttl)
                return (model_adapter or model)(messages)
            def guarded_analyze(args):
                store.renew(lease,ttl)
                return analyze(args)
            harness = Harness(guarded_model, {"analyze": (
                lambda a: isinstance(a,dict) and set(a)=={"text"} and a["text"]==goal,
                guarded_analyze)})
            result = harness.run(goal)
            store.finish_task(lease,result)
        except LostLease:
            store.acknowledge_cancel(lease)
        except Exception:
            try:
                store.fail_task(lease)
            except LostLease:
                store.acknowledge_cancel(lease)
        return True

def worker_loop(path, stop, model_adapter=None):
    worker = uuid.uuid4().hex
    while not stop.is_set():
        if not run_once(path,worker,ttl=90 if model_adapter else 30,model_adapter=model_adapter):
            stop.wait(.1)

def unique_json_pairs(pairs):
    obj={}
    for k,v in pairs:
        if k in obj:raise ValueError("duplicate JSON key")
        obj[k]=v
    return obj

def make_server(path, token, port=8765, store_factory=AgentStore, bind_host="127.0.0.1", submit_handler=None, max_run_body=MAX_BODY, authenticate=None, scoped_store_factory=None):
    if (authenticate is None)!=(scoped_store_factory is None):raise ValueError("scoped auth and store must be paired")
    if authenticate is None:
        if not isinstance(token,str) or not token or not token.isascii():
            raise ValueError("non-empty ASCII demo token required")
        with closing(store_factory(path)):
            pass

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, fmt, *args):
            # Do not log request bodies or credentials.
            pass

        def send_bytes(self, status, body, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type",content_type)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):
                pass

        def send_json(self,status,value):
            self.send_bytes(status,json.dumps(value,ensure_ascii=False).encode("utf-8"))

        def authorized(self):
            value = self.headers.get("Authorization","")
            if authenticate is not None:
                self.principal=authenticate(value)
                if self.principal is not None:return True
            elif hmac.compare_digest(value.encode("utf-8"),("Bearer "+token).encode("utf-8")):
                return True
            self.send_json(401,{"error":"unauthorized"})
            return False

        def request_store(self):
            return scoped_store_factory(self.principal) if authenticate is not None else store_factory(path)

        def do_POST(self):
            if not self.authorized():
                return
            path_parts = urlsplit(self.path).path.strip("/").split("/")
            if len(path_parts)==3 and path_parts[0]=="runs" and path_parts[2] in ("approve","cancel"):
                with closing(self.request_store()) as store:
                    run_id,action = path_parts[1:]
                    if store.task(run_id) is None:
                        self.send_json(404,{"error":"not found"})
                        return
                    try:
                        if action=="cancel":
                            store.cancel(run_id)
                        else:
                            size=int(self.headers.get("Content-Length","0"))
                            if not 0<size<=MAX_BODY:
                                raise ValueError("bad length")
                            body=json.loads(self.rfile.read(size))
                            if type(body["approve"]) is not bool or not isinstance(body["approval_id"],str):
                                raise ValueError("bad approval")
                            store.decide(run_id,body["approval_id"],body["approve"])
                        self.send_json(200,store.task(run_id))
                    except Conflict:
                        self.send_json(409,{"error":"approval conflict"})
                    except (ValueError,KeyError,TypeError,UnicodeError):
                        self.send_json(400,{"error":"invalid approval"})
                return
            if path_parts != ["runs"]:
                self.send_json(404,{"error":"not found"})
                return
            key = self.headers.get("Idempotency-Key","")
            try:
                size = int(self.headers.get("Content-Length","0"))
                if not 0 < size <= max_run_body or not 0 < len(key) <= 128:
                    raise ValueError("invalid length or key")
                data = json.loads(self.rfile.read(size), object_pairs_hook=unique_json_pairs)
                goal = data["goal"]
                gated = data.get("require_approval",False)
                if type(gated) is not bool:
                    raise ValueError("invalid approval flag")
                if not isinstance(goal,str) or not goal.strip() or len(goal.encode("utf-8"))>MAX_GOAL:
                    raise ValueError("invalid goal")
            except (ValueError,KeyError,TypeError,UnicodeError):
                self.send_json(400,{"error":"invalid goal, length or idempotency key"})
                return
            try:
                with closing(self.request_store()) as store:
                    run_id,created = (submit_handler(store,key,goal,gated,data) if submit_handler else store.submit_task(key,goal,gated))
                    self.send_json(202 if created else 200,store.task(run_id))
            except QuotaExceeded:
                self.send_json(429,{"error":"tenant outstanding run quota exhausted"})
            except Conflict:
                self.send_json(409,{"error":"idempotency conflict"})
            except (ValueError,KeyError,TypeError,UnicodeError):
                self.send_json(400,{"error":"invalid project submission"})

        def do_GET(self):
            if not self.authorized():
                return
            url = urlsplit(self.path)
            parts = url.path.strip("/").split("/")
            if len(parts) not in (2,3) or parts[0]!="runs" or (len(parts)==3 and parts[2]!="events"):
                self.send_json(404,{"error":"not found"})
                return
            run_id = parts[1]
            with closing(self.request_store()) as store:
                task = store.task(run_id)
                if task is None:
                    self.send_json(404,{"error":"not found"})
                    return
                if len(parts)==2:
                    self.send_json(200,task)
                    return
                try:
                    cursor = int(self.headers.get("Last-Event-ID",parse_qs(url.query).get("after",["0"])[0]))
                    if cursor < 0 or cursor > task["seq"]:
                        raise ValueError("invalid cursor")
                except ValueError:
                    self.send_json(400,{"error":"invalid cursor"})
                    return
                # Bounded SSE response: poll the durable log, flush each event,
                # and close at terminal state or after two seconds.
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream; charset=utf-8")
                self.send_header("Cache-Control","no-store")
                self.send_header("Connection","close")
                self.end_headers()
                deadline = time.monotonic()+2
                try:
                    while True:
                        for seq,kind,epoch in store.events(run_id,after=cursor):
                            data = json.dumps({"run_id":run_id,"seq":seq,"kind":kind,"epoch":epoch})
                            self.wfile.write(("id: %d\nevent: run\ndata: %s\n\n"%(seq,data)).encode())
                            self.wfile.flush()
                            cursor = seq
                        current = store.task(run_id)
                        if current["state"] in TERMINAL and cursor>=current["seq"]:
                            break
                        if time.monotonic()>=deadline:
                            break
                        time.sleep(.05)
                except (BrokenPipeError,ConnectionResetError,TimeoutError):
                    pass
                self.close_connection = True

    return ThreadingHTTPServer((bind_host,port),Handler)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",default="agent-demo.db")
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--api-only",action="store_true",help="run a separate worker process")
    args = parser.parse_args()
    token = os.environ.get("AGENT_DEMO_TOKEN","")
    if not token:
        parser.error("set AGENT_DEMO_TOKEN")
    server = make_server(args.db,token,args.port)
    stop = threading.Event()
    worker = threading.Thread(target=worker_loop,args=(args.db,stop),daemon=True)
    if not args.api_only:
        worker.start()
    print("Demo listening at http://127.0.0.1:%d"%server.server_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if worker.is_alive():
            worker.join(timeout=5)
        server.server_close()

if __name__=="__main__":
    main()

