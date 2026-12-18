"""Authorized lazy publication of verified delivery bundles; no arbitrary key API."""
import json
import os
import re
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
from artifact_ticket import Tickets,decode64
from artifact_objects import ArtifactObjects
from pg_store import open_db
from remote_sandbox import decode,id_arg
from secure_cell_db import assert_login,scoped_dsn
from tenant_contract import Grants,schema_for
from workspace_tools import canonical,digest


class NotFound(ValueError):pass


def owned_bundle(db,principal,rid):
    id_arg(rid)
    row=db.execute("""SELECT v.bundle_digest,v.bundle FROM verified_deliveries v
                      JOIN runs r ON r.id=v.run_id JOIN tenant_run_owners o ON o.run_id=r.id
                      WHERE r.id=%s AND r.state='succeeded' AND o.user_id=%s AND o.project_id=%s""",
                   (rid,principal.user,principal.project)).fetchone()
    if not row:raise NotFound("verified delivery not found")
    sha,bundle=row
    if digest(bundle)!=sha:raise ValueError("delivery digest mismatch")
    return sha,canonical(bundle).encode("utf-8")


class Broker:
    def __init__(self,grants,dsns,objects,tickets):
        self.grants,self.dsns,self.objects,self.tickets=grants,dsns,objects,tickets
        tenants={p.tenant for _,p in grants.entries}
        if set(dsns)!=tenants or set(objects)!=tenants:raise ValueError("missing tenant broker bindings")
        for t,dsn in dsns.items():
            if objects[t].tenant!=t:raise ValueError("artifact store mismatch")
            with closing(open_db(dsn,schema_for(t))) as db:assert_login(db,t,"artifact")

    def grant(self,principal,rid):
        tenant=principal.tenant
        with closing(open_db(self.dsns[tenant],schema_for(tenant))) as db:
            assert_login(db,tenant,"artifact")
            sha,data=owned_bundle(db,principal,rid)
            size=self.objects[tenant].publish(rid,sha,data)
            with db.transaction():
                db.execute("""INSERT INTO agent_artifacts.catalog VALUES(%s,%s,%s,%s)
                              ON CONFLICT(tenant,run_id) DO NOTHING""",(tenant,rid,sha,size))
                row=db.execute("SELECT bundle_digest,size_bytes FROM agent_artifacts.catalog WHERE tenant=%s AND run_id=%s",(tenant,rid)).fetchone()
                if row!=(sha,size):raise ValueError("catalog identity mismatch")
        ticket,expires=self.tickets.issue(principal,rid,sha)
        return {"ticket":ticket,"expires_at":expires,"digest":sha,"size_bytes":size}

    def read(self,principal,ticket):
        try:rid,sha=self.tickets.verify(ticket,principal)
        except ValueError:raise NotFound("invalid or expired ticket") from None
        tenant=principal.tenant
        with closing(open_db(self.dsns[tenant],schema_for(tenant))) as db:
            assert_login(db,tenant,"artifact")
            actual,data=owned_bundle(db,principal,rid)
            row=db.execute("SELECT bundle_digest,size_bytes FROM agent_artifacts.catalog WHERE tenant=%s AND run_id=%s",(tenant,rid)).fetchone()
            if actual!=sha or row!=(sha,len(data)):raise NotFound("artifact not found")
        return self.objects[tenant].read(rid,sha,row[1])


def make_server(broker,port=8766,host="127.0.0.1"):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup();self.connection.settimeout(5)
        def log_message(self,*_):pass
        def send(self,status,data):
            body=data if isinstance(data,bytes) else json.dumps(data,separators=(",",":")).encode()
            self.send_response(status);self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)));self.send_header("Cache-Control","no-store")
            self.end_headers()
            try:self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):pass
        def do_POST(self):
            p=broker.grants.authenticate(self.headers.get("Authorization",""))
            if p is None:self.send(401,{"error":"unauthorized"});return
            if self.path not in ("/artifacts/grant","/artifacts/read"):
                self.send(404,{"error":"not found"});return
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=4096:raise ValueError("invalid request size")
                data=decode(self.rfile.read(size))
                if not isinstance(data,dict):raise ValueError("invalid body")
                if self.path.endswith("/grant"):
                    if set(data)!={"run_id"}:raise ValueError("invalid request")
                    id_arg(data["run_id"])
                elif set(data)!={"ticket"} or not isinstance(data["ticket"],str):raise ValueError("invalid request")
            except (ValueError,TypeError,KeyError,UnicodeError):
                self.send(400,{"error":"invalid request"});return
            try:
                result=broker.grant(p,data["run_id"]) if self.path.endswith("/grant") else broker.read(p,data["ticket"])
                self.send(200,result)
            except NotFound:self.send(404,{"error":"not found"})
            except Exception:
                # Do not leak DB principals, token, provider response or content.
                self.send(503,{"error":"artifact temporarily unavailable"})
    return ThreadingHTTPServer((host,port),Handler)


def main():
    import boto3
    from botocore.config import Config
    grants=Grants(json.loads(os.environ["AGENT_TENANT_GRANTS"]))
    db=json.loads(os.environ["AGENT_ARTIFACT_DB_PASSWORDS"])
    creds=json.loads(os.environ["AGENT_ARTIFACT_S3_CREDENTIALS"])
    if set(db)!=set(creds) or len(set(db.values()))!=len(db):raise ValueError("distinct broker logins required")
    endpoint=os.environ["AGENT_ARTIFACT_S3_ENDPOINT"];u=urlsplit(endpoint)
    if not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment or u.path not in ("","/") or not (u.scheme=="https" or u.scheme=="http" and u.hostname=="127.0.0.1" and os.getenv("AGENT_ALLOW_LOCAL_S3_HTTP")=="1"):raise ValueError("use HTTPS or explicit loopback lab endpoint")
    if len({x["access_key"] for x in creds.values()})!=len(creds) or len({x["secret_key"] for x in creds.values()})!=len(creds):raise ValueError("distinct object store principals required")
    dsns={t:scoped_dsn(os.environ["AGENT_PG_DSN"],t,"artifact",pw) for t,pw in db.items()}
    objects={}
    for tenant,c in creds.items():
        if set(c)!={"access_key","secret_key"}:raise ValueError("invalid credential reference")
        client=boto3.client("s3",endpoint_url=endpoint,region_name="us-east-1",aws_access_key_id=c["access_key"],aws_secret_access_key=c["secret_key"],
                            config=Config(connect_timeout=3,read_timeout=3,retries={"total_max_attempts":1},s3={"addressing_style":"path"},proxies={}))
        objects[tenant]=ArtifactObjects(client,os.environ["AGENT_ARTIFACT_BUCKET"],tenant)
    tickets=Tickets(decode64(os.environ["AGENT_ARTIFACT_SIGNING_KEY"]),int(os.getenv("AGENT_ARTIFACT_TTL","60")))
    with make_server(Broker(grants,dsns,objects,tickets)) as server:server.serve_forever()


if __name__=="__main__":main()
