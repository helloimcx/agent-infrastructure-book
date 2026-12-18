"""Real DB/S3 fault injection; invoked as three ordered CI commands."""
import sys
import time
from contextlib import closing
from botocore.exceptions import ClientError
from psycopg import errors
from artifact_broker import NotFound
from artifact_objects import ArtifactObjects
from lifecycle_artifacts import broker_from_env,bindings,Collector,TABLE
from pg_store import open_db
from tenant_contract import schema_for
from tenant_fixture_grants import SCOPES


class Injected(Exception):pass


def crash(point):
    def hook(actual):
        if point==actual:raise Injected(point)
    return hook


def raises(kind,fn):
    try:fn()
    except kind:return
    raise AssertionError(f"expected {kind}")


def principal(b,who):
    return b.grants.authenticate("Bearer "+SCOPES[who][3])


def rows(db):
    return db.execute(f"SELECT run_id,bundle_digest,size_bytes,state FROM {TABLE} ORDER BY created_at,run_id").fetchall()


def prepare():
    b=broker_from_env();a=principal(b,"alice");beta=principal(b,"beta")
    # Both alpha Runs belong to same owner. Crash before and after S3 write.
    for p,points in ((a,["intent","put"]),(beta,["put"])):
        with closing(open_db(b.dsns[p.tenant],schema_for(p.tenant))) as db:
            ids=[r[0] for r in db.execute("SELECT run_id FROM verified_deliveries ORDER BY run_id")]
            assert len(ids)==len(points)
            for rid,point in zip(ids,points):
                raises(Injected,lambda:broker_from_env(crash(point)).grant(p,rid))
                row=next(r for r in rows(db) if r[0]==rid)
                assert row[3]=="publishing"
                if point=="put":assert len(b.objects[p.tenant].read(*row[:3]))==row[2]
                if p==a:
                    recovered=b.grant(p,rid);assert recovered["digest"]==row[1]
                    assert len(b.read(p,recovered["ticket"]))==row[2]
                    assert b.grant(p,rid)["digest"]==row[1]
                    # Unmanaged legacy object at same identity must be spared.
                    old=ArtifactObjects(b.objects["alpha"].client,b.objects["alpha"].bucket,"alpha")
                    old.publish(rid,row[1],b.read(p,recovered["ticket"]))
            assert all(r[3]==("ready" if p==a else "publishing") for r in rows(db))
            raises(errors.InsufficientPrivilege,lambda:db.execute(f"DELETE FROM {TABLE}"))
    print("Committed publishing intent survives injected faults; alpha retries recover, beta remains unresolved",flush=True)


def collect():
    dsns,objs=bindings("gc")
    a=Collector(dsns["alpha"],objs["alpha"]);b=Collector(dsns["beta"],objs["beta"])
    with closing(open_db(dsns["alpha"],"agent_artifacts")) as db:
        rs=rows(db);assert len(rs)==2 and all(r[3]=="ready" for r in rs)
        assert db.execute(f"SELECT count(*) FROM {TABLE} WHERE tenant='beta'").fetchone()==(0,)
        raises(errors.InsufficientPrivilege,lambda:db.execute(f"UPDATE {TABLE} SET protected_until=clock_timestamp()"))
        raises(errors.InsufficientPrivilege,lambda:db.execute("SELECT * FROM agent_tenant_alpha.verified_deliveries"))
        rid,sha,_,_=rs[0];obj=objs["alpha"]
        for op in (
            lambda:obj.client.get_object(Bucket=obj.bucket,Key=obj.key(rid,sha)),
            lambda:obj.client.put_object(Bucket=obj.bucket,Key=obj.key(rid,sha),Body=b"x"),
            lambda:obj.client.delete_object(Bucket=obj.bucket,Key=objs["beta"].key(rid,sha)),
            lambda:obj.client.delete_object(Bucket=obj.bucket,Key=ArtifactObjects(obj.client,obj.bucket,"alpha").key(rid,sha)),
            lambda:obj.client.list_objects_v2(Bucket=obj.bucket)):
            try:op()
            except ClientError as e:assert e.response["ResponseMetadata"]["HTTPStatusCode"]==403
            else:raise AssertionError("collector exceeded ACL")
        # Wait specifically for retention, not the outstanding ticket expiry.
        deadline=time.monotonic()+90
        while not db.execute(f"SELECT bool_and(retain_until<=clock_timestamp()) FROM {TABLE}").fetchone()[0]:
            assert time.monotonic()<deadline
            time.sleep(.2)
        assert db.execute(f"SELECT bool_and(protected_until>clock_timestamp()) FROM {TABLE}").fetchone()[0]
        assert a.step() is None and b.step() is None
        print("Expired retention with live ticket is not collectible; unresolved publishing is protected",flush=True)
        while not db.execute(f"SELECT bool_and(protected_until<=clock_timestamp()) FROM {TABLE}").fetchone()[0]:
            assert time.monotonic()<deadline
            time.sleep(.2)
        raises(Injected,lambda:Collector(dsns["alpha"],obj,crash("retiring")).step())
        assert [r[3] for r in rows(db)].count("retiring")==1
        raises(Injected,lambda:Collector(dsns["alpha"],obj,crash("delete")).step())
        assert [r[3] for r in rows(db)].count("retiring")==1
        assert a.sweep()==2 and a.sweep()==0
        assert all(r[3]=="deleted" for r in rows(db))
        assert b.sweep()==0
    print("Retirement survives pre-delete and post-delete faults; retry finalizes tombstones once",flush=True)


def verify():
    b=broker_from_env();a=principal(b,"alice");beta=principal(b,"beta")
    with closing(open_db(b.dsns["alpha"],schema_for("alpha"))) as db:
        for rid,sha,size,state in rows(db):
            assert state=="deleted"
            raises(NotFound,lambda:b.grant(a,rid))
            raises(ClientError,lambda:b.objects["alpha"].read(rid,sha,size))
            assert len(ArtifactObjects(b.objects["alpha"].client,b.objects["alpha"].bucket,"alpha").read(rid,sha,size))==size
            assert db.execute("SELECT count(*) FROM verified_deliveries WHERE run_id=%s",(rid,)).fetchone()==(1,)
    with closing(open_db(b.dsns["beta"],schema_for("beta"))) as db:
        rid,sha,size,state=rows(db)[0];assert state=="publishing"
        assert len(b.objects["beta"].read(rid,sha,size))==size
        g=b.grant(beta,rid);assert len(b.read(beta,g["ticket"]))==size
        from smoke_secure_tenant_cluster import call
        code,ticket=call("beta","grant",{"run_id":rid});assert code==200
        assert call("beta","read",{"ticket":ticket["ticket"]})[0]==200
        assert call("alice","read",{"ticket":ticket["ticket"]})[0]==404
    print("No resurrection, legacy and PG source retained, beta recovered independently",flush=True)


if __name__=="__main__":{"prepare":prepare,"collect":collect,"verify":verify}[sys.argv[1]]()
