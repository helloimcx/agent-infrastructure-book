"""Per-cell read-only exporter and authenticated metadata timeline."""
import argparse
import hashlib
import hmac
import json
import os
import re
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit,parse_qs
from psycopg.rows import dict_row
from pg_store import open_db
from secure_cell_db import assert_login
from tenant_contract import schema_for
from ops_metrics import DIMENSIONS,render

class Observer:
    def __init__(self,dsn,tenant,trace_hash):
        if not re.fullmatch("[a-f0-9]{64}",trace_hash):raise ValueError("invalid trace hash")
        self.dsn,self.tenant,self.trace_hash=dsn,tenant,trace_hash
    def connect(self):
        db=open_db(self.dsn,schema_for(self.tenant))
        try:assert_login(db,self.tenant,"observer")
        except BaseException:db.close();raise
        return db
    def authorized(self,header):
        return bool(header and header.startswith("Bearer ") and len(header)<=512 and
                    hmac.compare_digest(hashlib.sha256(header[7:].encode()).hexdigest(),self.trace_hash))
    def metrics(self):
        with closing(self.connect()) as db,db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            groups={metric:dict(db.execute(f"SELECT {label},count(*) FROM {table} GROUP BY {label}").fetchall())
                    for metric,table,label,_ in DIMENSIONS}
            cases={(k,s):n for k,s,n in db.execute("SELECT kind,status,count(*) FROM reconciliation_cases GROUP BY kind,status")}
            tokens,unapplied=db.execute("SELECT coalesce(sum(total_tokens) FILTER(WHERE state='known'),0),count(*) FILTER(WHERE NOT applied) FROM usage_ledger").fetchone()
            age=db.execute("""SELECT coalesce(max(greatest(0,extract(epoch FROM (now()-e.created_at)))),0)
                FROM runs r JOIN run_events e ON e.run_id=r.id AND e.seq=r.seq WHERE r.state='needs_reconciliation'""").fetchone()[0]
            return render(groups,cases,dict(agent_reported_model_tokens=tokens,agent_usage_unapplied=unapplied,agent_oldest_parked_age_seconds=int(age)))
    def trace(self,rid,after):
        with closing(self.connect()) as db,db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            db.row_factory=dict_row
            run=db.execute("""SELECT r.id AS run_id,r.state,r.epoch,r.seq,r.created_at,c.phase,c.profile_version
                    FROM runs r JOIN checkpoints c ON c.run_id=r.id WHERE r.id=%s""",(rid,)).fetchone()
            if run is None:return None
            events=db.execute("SELECT seq,kind,epoch,created_at FROM run_events WHERE run_id=%s AND seq>%s ORDER BY seq LIMIT 201",(rid,after)).fetchall()
            for event in events:
                if not re.fullmatch("[a-z0-9_]{1,64}",event["kind"]):event["kind"]="other"
            def select(query):return db.execute(query,(rid,)).fetchall()
            return {"cell":self.tenant,"run":run,"events":events[:200],
                "next_after":events[199]["seq"] if len(events)>200 else None,
                "usage":select("""SELECT u.request_id,u.epoch,u.state,u.applied,u.total_tokens,m.state AS capability_state,
                    m.generation,m.issued_at,m.consumed_at,m.completed_at FROM usage_ledger u
                    LEFT JOIN model_capabilities m USING(request_id) WHERE u.run_id=%s ORDER BY u.request_id LIMIT 128"""),
                "operations":select("""SELECT o.operation_id,o.round_no,o.position,o.state,o.digest AS intent_digest,
                    i.digest AS snapshot_digest,o.execution_id,q.provider_state,q.exit_code,q.oom,q.truncated,
                    coalesce(d.count,0) AS deferrals FROM harness_operations o LEFT JOIN execution_inputs i USING(operation_id)
                    LEFT JOIN command_receipts q USING(operation_id) LEFT JOIN provider_transport_deferrals d USING(operation_id)
                    WHERE o.run_id=%s ORDER BY o.round_no,o.position LIMIT 128"""),
                "sandbox":select("SELECT resource_id,node_id,state,identity,claim_epoch FROM sandbox_resources WHERE run_id=%s"),
                "cases":select("""SELECT parked_epoch,revision,kind,status,decision_id,action,decided_at
                    FROM reconciliation_cases WHERE run_id=%s ORDER BY parked_epoch DESC LIMIT 100""")}
def serve(observer,port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def reply(self,code,body,content="application/json"):
            if content=="application/json":body=json.dumps(body,default=str)
            data=body.encode();self.send_response(code);self.send_header("Content-Type",content)
            self.send_header("Cache-Control","no-store");self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
        def do_GET(self):
            try:
                if self.path=="/metrics":self.reply(200,observer.metrics(),"text/plain; version=0.0.4");return
                if self.path=="/health":
                    with closing(observer.connect()) as db:db.execute("SELECT 1 FROM runs LIMIT 1")
                    self.reply(200,{"status":"ok"});return
                path=urlsplit(self.path)
                if not re.fullmatch("/trace/[a-f0-9]{32}",path.path):self.reply(404,{"error":"not found"});return
                if not observer.authorized(self.headers.get("Authorization")):self.reply(401,{"error":"unauthorized"});return
                q=parse_qs(path.query,strict_parsing=True) if path.query else {}
                if q and (set(q)!={"after"} or len(q["after"])!=1 or not re.fullmatch("[0-9]{1,18}",q["after"][0])):
                    self.reply(400,{"error":"invalid cursor"});return
                trace=observer.trace(path.path.split("/")[-1],int(q["after"][0]) if q else 0)
                if trace is None:self.reply(404,{"error":"not found"})
                else:self.reply(200,trace)
            except ValueError:self.reply(400,{"error":"invalid request"})
            except Exception:self.reply(503,{"error":"observation unavailable"})
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:server.serve_forever()

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--port",type=int,required=True);a=p.parse_args()
    serve(Observer(os.environ["AGENT_PG_DSN"],os.environ["AGENT_TENANT"],os.environ["AGENT_OBSERVER_TRACE_HASH"]),a.port)
