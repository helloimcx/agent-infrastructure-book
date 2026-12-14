"""Loopback-only teaching Agent Server. No shell, external model or network tools."""
import argparse
import hmac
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

class Conflict(ValueError):
    pass

class AgentStore(RuntimeStore):
    def __init__(self, path, clock=time.time):
        super().__init__(path, clock)
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests (
            run_id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL,
            goal TEXT NOT NULL, result TEXT)""")

    def submit_task(self, key, goal):
        with self.transaction():
            row = self.db.execute(
                "SELECT run_id,goal FROM requests WHERE request_key=?", (key,)).fetchone()
            if row:
                if row[1] != goal:
                    raise Conflict("idempotency key reused with different goal")
                return row[0], False
            run_id = uuid.uuid4().hex
            self.db.execute("INSERT INTO runs(id,state) VALUES (?,'queued')", (run_id,))
            self.db.execute("INSERT INTO requests(run_id,request_key,goal) VALUES (?,?,?)",
                            (run_id,key,goal))
            self._event(run_id,"queued",0)
            return run_id, True

    def task(self, run_id):
        row = self.db.execute("""SELECT r.id,r.state,r.epoch,r.seq,q.result
            FROM runs r JOIN requests q ON r.id=q.run_id WHERE r.id=?""",
            (run_id,)).fetchone()
        if row is None:
            return None
        return dict(zip(("run_id","state","epoch","seq","result"),row))

    def goal(self, run_id):
        return self.db.execute("SELECT goal FROM requests WHERE run_id=?", (run_id,)).fetchone()[0]

    def finish_task(self, lease, result):
        with self.transaction():
            self._owned(lease, self.clock())
            self.db.execute("UPDATE requests SET result=? WHERE run_id=?", (result,lease.run_id))
            self.db.execute("""UPDATE runs SET state='succeeded',worker=NULL,expiry=NULL
                WHERE id=?""", (lease.run_id,))
            self._event(lease.run_id,"succeeded",lease.epoch)

def run_once(path, worker, clock=time.time, ttl=30):
    with closing(AgentStore(path, clock)) as store:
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
            harness = Harness(model, {"analyze": (
                lambda a: isinstance(a,dict) and set(a)=={"text"} and a["text"]==goal,
                analyze)})
            result = harness.run(goal)
            store.finish_task(lease,result)
        except LostLease:
            # Another owner may have taken over; never publish a stale result.
            pass
        return True

def worker_loop(path, stop):
    worker = uuid.uuid4().hex
    while not stop.is_set():
        if not run_once(path,worker):
            stop.wait(.1)

def make_server(path, token, port=8765):
    if not isinstance(token,str) or not token or not token.isascii():
        raise ValueError("non-empty ASCII demo token required")
    with closing(AgentStore(path)):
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
            if hmac.compare_digest(value.encode("utf-8"),("Bearer "+token).encode("utf-8")):
                return True
            self.send_json(401,{"error":"unauthorized"})
            return False

        def do_POST(self):
            if not self.authorized():
                return
            if urlsplit(self.path).path != "/runs":
                self.send_json(404,{"error":"not found"})
                return
            key = self.headers.get("Idempotency-Key","")
            try:
                size = int(self.headers.get("Content-Length","0"))
                if not 0 < size <= MAX_BODY or not 0 < len(key) <= 128:
                    raise ValueError("invalid length or key")
                data = json.loads(self.rfile.read(size))
                goal = data["goal"]
                if not isinstance(goal,str) or not goal.strip() or len(goal.encode("utf-8"))>MAX_GOAL:
                    raise ValueError("invalid goal")
            except (ValueError,KeyError,TypeError,UnicodeError):
                self.send_json(400,{"error":"invalid goal, length or idempotency key"})
                return
            try:
                with closing(AgentStore(path)) as store:
                    run_id,created = store.submit_task(key,goal)
                    self.send_json(202 if created else 200,store.task(run_id))
            except Conflict:
                self.send_json(409,{"error":"idempotency conflict"})

        def do_GET(self):
            if not self.authorized():
                return
            url = urlsplit(self.path)
            parts = url.path.strip("/").split("/")
            if len(parts) not in (2,3) or parts[0]!="runs" or (len(parts)==3 and parts[2]!="events"):
                self.send_json(404,{"error":"not found"})
                return
            run_id = parts[1]
            with closing(AgentStore(path)) as store:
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
                        if current["state"]=="succeeded" and cursor>=current["seq"]:
                            break
                        if time.monotonic()>=deadline:
                            break
                        time.sleep(.05)
                except (BrokenPipeError,ConnectionResetError,TimeoutError):
                    pass
                self.close_connection = True

    return ThreadingHTTPServer(("127.0.0.1",port),Handler)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",default="agent-demo.db")
    parser.add_argument("--port",type=int,default=8765)
    args = parser.parse_args()
    token = os.environ.get("AGENT_DEMO_TOKEN","")
    if not token:
        parser.error("set AGENT_DEMO_TOKEN")
    server = make_server(args.db,token,args.port)
    stop = threading.Event()
    worker = threading.Thread(target=worker_loop,args=(args.db,stop),daemon=True)
    worker.start()
    print("Demo listening at http://127.0.0.1:%d"%server.server_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        worker.join(timeout=5)
        server.server_close()

if __name__=="__main__":
    main()
