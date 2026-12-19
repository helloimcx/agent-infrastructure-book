"""One-use, reservation-bound model proxy; provider credentials never leave it."""
import argparse
import hashlib
import hmac
import json
import os
import secrets
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from llm_command_model import LLMCommandModel,MAX_RESPONSE
from llm_command_service import read_profile
from command_cluster_project import COMMAND_REGISTRY
from model_proxy_client import TOKEN,validate_bootstrap
from pg_store import open_db
from remote_sandbox import decode,id_arg
from secure_cell_db import assert_login
from tenant_contract import HEX,identifier,schema_for
from workspace_tools import tool_definitions,digest


class Denied(Exception):pass


def hash_token(token):return hashlib.sha256(token.encode("ascii")).hexdigest()


def claim_shape(claim):
    if not isinstance(claim,dict) or set(claim)!={"run_id","worker","epoch","request_id"} or type(claim["epoch"]) is not int or not 1<=claim["epoch"]<=2**63-1:
        raise ValueError("invalid reservation")
    return id_arg(claim["request_id"]),id_arg(claim["run_id"]),id_arg(claim["worker"]),claim["epoch"]


def contains_secret(value,key):
    if isinstance(value,str):return key in value
    if isinstance(value,dict):return any(contains_secret(k,key) or contains_secret(v,key) for k,v in value.items())
    if isinstance(value,list):return any(contains_secret(v,key) for v in value)
    return False


class SecretBroker:
    def __init__(self,dsn,tenant,bootstrap_digest,provider_key,ttl=30,hook=lambda _:None):
        self.dsn,self.tenant,self.schema=dsn,identifier(tenant),schema_for(tenant)
        if not isinstance(bootstrap_digest,str) or not HEX.fullmatch(bootstrap_digest) or type(ttl) is not int or not 1<=ttl<=60:
            raise ValueError("invalid broker configuration")
        self.bootstrap_digest,self.ttl,self.hook=bootstrap_digest,ttl,hook
        self.profile=read_profile(dsn,self.schema)
        with closing(self.connect()) as db:
            if db.execute("SELECT version FROM unified_profile WHERE id=1").fetchone()!=(self.profile.version,):
                raise ValueError("profile identity")
            db.execute("SELECT generation,enabled FROM model_identity_policy WHERE id=1").fetchone()
        self.model=LLMCommandModel(self.profile.base_url,provider_key,self.profile.model,
            tool_definitions(COMMAND_REGISTRY),self.profile.max_completion_tokens,self.profile.max_context_bytes)

    def connect(self):
        db=open_db(self.dsn,self.schema)
        try:assert_login(db,self.tenant,"model")
        except BaseException:db.close();raise
        return db

    def authenticate(self,header):
        try:
            if not header.startswith("Bearer "):return False
            return hmac.compare_digest(hash_token(validate_bootstrap(header[7:])),self.bootstrap_digest)
        except (TypeError,ValueError):return False

    def policy(self,db):
        generation,enabled=db.execute("SELECT generation,enabled FROM model_identity_policy WHERE id=1 FOR UPDATE").fetchone()
        if not enabled:raise Denied()
        return generation

    def reservation(self,db,req,rid,worker,epoch):
        row=db.execute("""SELECT c.phase,c.history FROM usage_ledger u
            JOIN runs r ON r.id=u.run_id JOIN checkpoints c ON c.run_id=r.id
            WHERE u.request_id=%s AND u.run_id=%s AND r.worker=%s AND u.epoch=%s
            AND r.epoch=u.epoch AND r.state='running' AND r.expiry>clock_timestamp()
            AND u.state='pending' AND NOT u.applied AND u.profile_version=%s
            AND c.profile_version=u.profile_version AND c.phase IN ('first_model','final_model')""",
            (req,rid,worker,epoch,self.profile.version)).fetchone()
        if row is None:raise Denied()
        return row

    def grant(self,claim):
        req,rid,worker,epoch=claim_shape(claim)
        cap=secrets.token_urlsafe(32)
        with closing(self.connect()) as db,db.transaction():
            generation=self.policy(db)
            phase,history=self.reservation(db,req,rid,worker,epoch)
            row=db.execute("""INSERT INTO model_capabilities
                (request_id,run_id,worker,epoch,profile_version,generation,phase,history_digest,token_digest,expires_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+%s*interval '1 second')
                ON CONFLICT(request_id) DO NOTHING RETURNING floor(extract(epoch FROM expires_at))::bigint""",
                (req,rid,worker,epoch,self.profile.version,generation,phase,digest(history),hash_token(cap),self.ttl)).fetchone()
            if not row:raise Denied()
        # Never store raw capability or return it before commit.
        return {"capability":cap,"expires_at":row[0]}

    def redeem(self,cap):
        if not isinstance(cap,str) or not TOKEN.fullmatch(cap):raise ValueError("invalid capability")
        with closing(self.connect()) as db,db.transaction():
            generation=self.policy(db)
            row=db.execute("""SELECT request_id,run_id,worker,epoch,phase,history_digest FROM model_capabilities
                WHERE token_digest=%s AND state='issued' AND generation=%s AND profile_version=%s
                AND expires_at>clock_timestamp() FOR UPDATE""",
                (hash_token(cap),generation,self.profile.version)).fetchone()
            if not row:raise Denied()
            req,rid,worker,epoch,old_phase,old_digest=row
            phase,history=self.reservation(db,req,rid,worker,epoch)
            if phase!=old_phase or digest(history)!=old_digest:raise Denied()
            db.execute("UPDATE model_capabilities SET state='consumed',consumed_at=clock_timestamp() WHERE request_id=%s",(req,))
        # One-way admission fence. No retry after commit even if the caller
        # disconnects or the process dies before/after the upstream request.
        self.hook("consumed")
        result={}
        def settle(response_id,usage):result.update(response_id=response_id,usage=usage)
        try:
            reason,message=self.model.complete(phase,history,settle)
            result.update(reason=reason,message=message)
            if set(result)!={"reason","message","response_id","usage"} or contains_secret(result,self.model._key):
                raise ValueError("unsafe upstream response")
            if len(json.dumps(result,ensure_ascii=False,allow_nan=False).encode())>MAX_RESPONSE:
                raise ValueError("response limit")
        except Exception:
            self.finish(req,"unusable")
            raise RuntimeError("upstream result unavailable") from None
        self.hook("returned")
        self.finish(req,"returned")
        return result

    def finish(self,request_id,state):
        with closing(self.connect()) as db,db.transaction():
            if db.execute("""UPDATE model_capabilities SET state=%s,completed_at=clock_timestamp()
                WHERE request_id=%s AND state='consumed'""",(state,request_id)).rowcount!=1:
                raise RuntimeError("invalid completion state")


def make_server(broker,port):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup();self.connection.settimeout(5)
        def log_message(self,*_):pass
        def send(self,code,obj):
            body=json.dumps(obj,separators=(",",":"),ensure_ascii=False).encode()
            self.send_response(code);self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)));self.send_header("Cache-Control","no-store")
            self.end_headers()
            try:self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):pass
        def do_GET(self):
            self.send(200,{"status":"ready"}) if self.path=="/health" else self.send(404,{"error":"not found"})
        def do_POST(self):
            if not broker.authenticate(self.headers.get("Authorization","")):
                self.send(401,{"error":"unauthorized"});return
            if self.path not in ("/identity/grant","/model/complete"):
                self.send(404,{"error":"not found"});return
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=4096:raise ValueError("invalid body")
                body=decode(self.rfile.read(size))
                if self.path=="/identity/grant":claim_shape(body)
                elif not isinstance(body,dict) or set(body)!={"capability"} or not isinstance(body["capability"],str) or not TOKEN.fullmatch(body["capability"]):
                    raise ValueError("invalid capability")
            except (ValueError,TypeError,KeyError,UnicodeError):
                self.send(400,{"error":"invalid request"});return
            try:
                self.send(200,broker.grant(body) if self.path=="/identity/grant" else broker.redeem(body["capability"]))
            except Denied:self.send(403,{"error":"denied"})
            except Exception:self.send(503,{"error":"model temporarily unavailable"})
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)


def main():
    p=argparse.ArgumentParser();p.add_argument("--port",required=True,type=int);a=p.parse_args()
    broker=SecretBroker(os.environ["AGENT_PG_DSN"],os.environ["AGENT_TENANT"],
        os.environ["AGENT_WORKLOAD_BOOTSTRAP_HASH"],os.environ["AGENT_MODEL_API_KEY"],int(os.getenv("AGENT_WORKLOAD_TTL","30")))
    if broker.profile.base_url.startswith("https:") and os.getenv("AGENT_CONFIRM_LIVE")!="1":
        raise ValueError("explicit live confirmation required")
    with make_server(broker,a.port) as server:server.serve_forever()


if __name__=="__main__":main()
