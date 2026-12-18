"""Crash-retry publication, ticket protection and ledger-only deletion.

Publishing is never a GC candidate: an unresolved write must be investigated or
retried by the owner. Tombstones are permanent. Fresh deployments only.
"""
import json
import hmac
import os
from contextlib import closing
from artifact_broker import Broker,NotFound,owned_bundle,make_server
from artifact_objects import ArtifactObjects,object_key,LIMIT
from artifact_ticket import Tickets,decode64
from pg_store import open_db
from secure_cell_db import assert_login,scoped_dsn
from tenant_contract import Grants,schema_for

TABLE="agent_artifacts.lifecycle"

class LifecycleObjects(ArtifactObjects):
    def key(self,rid,sha):
        return object_key(self.tenant,rid,sha).replace(f"deliveries/{self.tenant}/",f"deliveries/{self.tenant}/lifecycle/",1)

    def delete(self,rid,sha):
        result=self.client.delete_object(Bucket=self.bucket,Key=self.key(rid,sha))
        if result.get("ResponseMetadata",{}).get("HTTPStatusCode") not in (200,204):
            raise RuntimeError("delete not acknowledged")


def locked(db,tenant,rid):
    return db.execute(f"""SELECT bundle_digest,size_bytes,state,retain_until,protected_until
        FROM {TABLE} WHERE tenant=%s AND run_id=%s FOR UPDATE""",(tenant,rid)).fetchone()


def db_tickets(db,tickets):
    now=db.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()[0]
    return Tickets(tickets.key,tickets.ttl,clock=lambda:now)


class LifecycleBroker(Broker):
    def __init__(self,grants,dsns,objects,tickets,retain_seconds=86400,hook=lambda _:None):
        if type(retain_seconds) is not int or not 1<=retain_seconds<=31536000:
            raise ValueError("invalid retention")
        super().__init__(grants,dsns,objects,tickets)
        self.retention,self.hook=retain_seconds,hook
        self.tickets=Tickets(hmac.digest(tickets.key,b"agent-artifact-lifecycle-v1","sha256"),tickets.ttl)

    def grant(self,principal,rid):
        t=principal.tenant;obj=self.objects[t]
        with closing(open_db(self.dsns[t],schema_for(t))) as db:
            assert_login(db,t,"artifact")
            sha,data=owned_bundle(db,principal,rid);size=len(data)
            if not 1<=size<=LIMIT:raise ValueError("invalid artifact size")
            # Commit intent BEFORE any external write.
            db.execute(f"""INSERT INTO {TABLE}(tenant,run_id,bundle_digest,size_bytes)
                VALUES(%s,%s,%s,%s) ON CONFLICT(tenant,run_id) DO NOTHING""",(t,rid,sha,size))
            self.hook("intent")
            with db.transaction():
                row=locked(db,t,rid)
                if row[:2]!=(sha,size):raise ValueError("immutable ledger identity mismatch")
                if row[2] in ("retiring","deleted"):raise NotFound("artifact retired")
                if row[2]=="publishing":
                    obj.publish(rid,sha,data)
                    self.hook("put")
                    db.execute(f"""UPDATE {TABLE} SET state='ready',
                        retain_until=clock_timestamp()+%s*interval '1 second'
                        WHERE tenant=%s AND run_id=%s""",(self.retention,t,rid))
                else:
                    if not db.execute("SELECT %s>clock_timestamp()",(row[3],)).fetchone()[0]:
                        raise NotFound("retention expired")
                    obj.read(rid,sha,size)
                ticket,expires=db_tickets(db,self.tickets).issue(principal,rid,sha)
                db.execute(f"""UPDATE {TABLE} SET protected_until=greatest(protected_until,to_timestamp(%s))
                    WHERE tenant=%s AND run_id=%s""",(expires,t,rid))
            return {"ticket":ticket,"expires_at":expires,"digest":sha,"size_bytes":size}

    def read(self,principal,ticket):
        t=principal.tenant
        with closing(open_db(self.dsns[t],schema_for(t))) as db,db.transaction():
            assert_login(db,t,"artifact")
            try:rid,sha=db_tickets(db,self.tickets).verify(ticket,principal)
            except ValueError:raise NotFound("invalid or expired ticket") from None
            actual,data=owned_bundle(db,principal,rid)
            row=locked(db,t,rid)
            if not row or row[:3]!=(actual,len(data),"ready") or actual!=sha:
                raise NotFound("artifact not found")
            # Recheck after waiting on the row lock.
            try:db_tickets(db,self.tickets).verify(ticket,principal)
            except ValueError:raise NotFound("expired ticket") from None
            return self.objects[t].read(rid,sha,len(data))


class Collector:
    def __init__(self,dsn,objects,hook=lambda _:None):
        self.dsn,self.objects,self.hook=dsn,objects,hook

    def step(self):
        t=self.objects.tenant
        with closing(open_db(self.dsn,"agent_artifacts")) as db:
            assert_login(db,t,"gc")
            with db.transaction():
                row=db.execute(f"""SELECT run_id,bundle_digest,state FROM {TABLE}
                    WHERE tenant=%s AND (state='retiring' OR
                    (state='ready' AND retain_until<=clock_timestamp() AND protected_until<=clock_timestamp()))
                    ORDER BY (state='retiring') DESC,created_at,run_id LIMIT 1 FOR UPDATE SKIP LOCKED""",(t,)).fetchone()
                if row is None:return None
                rid,sha,state=row
                if state=="ready":
                    db.execute(f"UPDATE {TABLE} SET state='retiring' WHERE tenant=%s AND run_id=%s",(t,rid))
            self.hook("retiring")
            # Durable retirement precedes deletion; lock again to avoid duplicate
            # simultaneous deletes by cooperative collectors.
            with db.transaction():
                row=locked(db,t,rid)
                if row[2]=="retiring":
                    self.objects.delete(rid,sha)
                    self.hook("delete")
                    db.execute(f"""UPDATE {TABLE} SET state='deleted',deleted_at=clock_timestamp()
                        WHERE tenant=%s AND run_id=%s""",(t,rid))
            return rid

    def sweep(self,limit=100):
        if not 1<=limit<=1000:raise ValueError("invalid sweep limit")
        count=0
        while count<limit and self.step() is not None:count+=1
        return count


def bindings(kind):
    import boto3
    from botocore.config import Config
    from urllib.parse import urlsplit
    p="AGENT_ARTIFACT_" if kind=="artifact" else "AGENT_GC_"
    passwords=json.loads(os.environ[p+"DB_PASSWORDS"]);creds=json.loads(os.environ[p+"S3_CREDENTIALS"])
    endpoint=os.environ["AGENT_ARTIFACT_S3_ENDPOINT"];u=urlsplit(endpoint)
    if not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment or u.path not in ("","/") or not (u.scheme=="https" or u.scheme=="http" and u.hostname=="127.0.0.1" and os.getenv("AGENT_ALLOW_LOCAL_S3_HTTP")=="1"):
        raise ValueError("HTTPS or explicit loopback lab required")
    if set(passwords)!=set(creds) or len(set(passwords.values()))!=len(passwords) or len({c["access_key"] for c in creds.values()})!=len(creds) or len({c["secret_key"] for c in creds.values()})!=len(creds):
        raise ValueError("distinct tenant credentials required")
    dsns={t:scoped_dsn(os.environ["AGENT_PG_DSN"],t,kind,pw) for t,pw in passwords.items()}
    objects={}
    for t,c in creds.items():
        if set(c)!={"access_key","secret_key"}:raise ValueError("invalid object credentials")
        client=boto3.client("s3",endpoint_url=endpoint,region_name="us-east-1",aws_access_key_id=c["access_key"],aws_secret_access_key=c["secret_key"],
            config=Config(connect_timeout=3,read_timeout=3,retries={"total_max_attempts":1},s3={"addressing_style":"path"},proxies={}))
        objects[t]=LifecycleObjects(client,os.environ["AGENT_ARTIFACT_BUCKET"],t)
    return dsns,objects


def broker_from_env(hook=lambda _:None):
    dsns,objects=bindings("artifact")
    return LifecycleBroker(Grants(json.loads(os.environ["AGENT_TENANT_GRANTS"])),dsns,objects,
        Tickets(decode64(os.environ["AGENT_ARTIFACT_SIGNING_KEY"]),int(os.getenv("AGENT_ARTIFACT_TTL","60"))),
        int(os.getenv("AGENT_ARTIFACT_RETENTION","86400")),hook)


if __name__=="__main__":
    import sys
    if sys.argv[1:]==["gc"]:
        dsns,objects=bindings("gc")
        for t in sorted(dsns):print(t,Collector(dsns[t],objects[t]).sweep(),flush=True)
    elif not sys.argv[1:]:
        with make_server(broker_from_env()) as server:server.serve_forever()
    else:raise SystemExit("expected no arguments or gc")
