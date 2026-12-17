"""PostgreSQL placement, immutable node binding, and fenced health probes."""
import uuid
from contextlib import closing
from dataclasses import dataclass

from pg_store import open_db
from persistent_runtime import LostLease
from managed_control import ControlStore,Intent
from cluster_nodes import NodeBinding,choose_node,probe
from remote_sandbox import id_arg
from sandbox_pool import LeaseLost

DDL=("""CREATE TABLE IF NOT EXISTS sandbox_nodes(node_id text PRIMARY KEY,url text NOT NULL UNIQUE,
    capacity integer NOT NULL CHECK(capacity BETWEEN 1 AND 32),provider_id text NOT NULL UNIQUE,
    health text NOT NULL DEFAULT 'unknown' CHECK(health IN ('unknown','healthy','unavailable','quarantined')),
    last_seen timestamptz,healthy_until timestamptz,next_probe timestamptz NOT NULL DEFAULT clock_timestamp(),
    probe_worker text,probe_epoch bigint NOT NULL DEFAULT 0,probe_expiry timestamptz,
    CHECK((probe_worker IS NULL)=(probe_expiry IS NULL)),CHECK((health='healthy')=(healthy_until IS NOT NULL)))""",
    """ALTER TABLE sandbox_resources ADD COLUMN IF NOT EXISTS node_id text REFERENCES sandbox_nodes(node_id)""",
    """ALTER TABLE sandbox_resources ALTER COLUMN node_id SET NOT NULL""",
    """CREATE INDEX IF NOT EXISTS sandbox_node_active ON sandbox_resources(node_id) WHERE state!='destroyed'""",
    """CREATE OR REPLACE FUNCTION keep_sandbox_node_binding() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF NEW.node_id IS DISTINCT FROM OLD.node_id THEN RAISE EXCEPTION 'resource node binding is immutable'; END IF; RETURN NEW; END; $$""",
    """DROP TRIGGER IF EXISTS sandbox_node_immutable ON sandbox_resources""",
    """CREATE TRIGGER sandbox_node_immutable BEFORE UPDATE OF node_id ON sandbox_resources FOR EACH ROW EXECUTE FUNCTION keep_sandbox_node_binding()""",
    """CREATE OR REPLACE FUNCTION keep_node_configuration() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF (NEW.node_id,NEW.url,NEW.capacity,NEW.provider_id) IS DISTINCT FROM (OLD.node_id,OLD.url,OLD.capacity,OLD.provider_id) THEN
        RAISE EXCEPTION 'node configuration is immutable'; END IF; RETURN NEW; END; $$""",
    """DROP TRIGGER IF EXISTS node_configuration_immutable ON sandbox_nodes""",
    """CREATE TRIGGER node_configuration_immutable BEFORE UPDATE ON sandbox_nodes FOR EACH ROW EXECUTE FUNCTION keep_node_configuration()""")


def read_bindings(db):
    return [NodeBinding(*row) for row in db.execute("SELECT node_id,url,capacity,provider_id FROM sandbox_nodes ORDER BY node_id").fetchall()]


def initialize_nodes(dsn,schema,bindings):
    if not bindings or len({b.node_id for b in bindings})!=len(bindings) or len({b.provider_id for b in bindings})!=len(bindings): raise ValueError("invalid node bindings")
    with closing(open_db(dsn,schema)) as db,db.transaction():
        db.execute("SELECT id FROM sandbox_config WHERE id=1 FOR UPDATE")
        for statement in DDL: db.execute(statement)
        for b in bindings:
            id_arg(b.provider_id)
            db.execute("INSERT INTO sandbox_nodes(node_id,url,capacity,provider_id) VALUES(%s,%s,%s,%s) ON CONFLICT(node_id) DO NOTHING",(b.node_id,b.url,b.capacity,b.provider_id))
        if read_bindings(db)!=sorted(bindings,key=lambda b:b.node_id): raise ValueError("node inventory differs; use dedicated schema")


def reserve_cluster(db,run_id):
    # Caller holds Run row lock. Existing assignments never change nodes.
    old=db.execute("""SELECT s.resource_id,s.state,s.identity,n.health='healthy' AND n.healthy_until>clock_timestamp()
        FROM sandbox_resources s JOIN sandbox_nodes n USING(node_id) WHERE s.run_id=%s""",(run_id,)).fetchone()
    if old: return old[:3] if old[1]!="ready" or old[3] else (old[0],"waiting_node",old[2])
    capacity=db.execute("SELECT capacity FROM sandbox_config WHERE id=1 FOR UPDATE").fetchone()[0]
    # Lock all node rows in stable order then evaluate health using DB time.
    db.execute("SELECT node_id FROM sandbox_nodes ORDER BY node_id FOR UPDATE").fetchall()
    rows=db.execute("""SELECT n.node_id,n.capacity,coalesce(n.health='healthy' AND n.healthy_until>clock_timestamp(),false),
        count(s.resource_id) FILTER(WHERE s.state!='destroyed'),count(s.resource_id)
        FROM sandbox_nodes n LEFT JOIN sandbox_resources s USING(node_id) GROUP BY n.node_id,n.capacity,n.health,n.healthy_until""").fetchall()
    if sum(row[3] for row in rows)>=capacity: return None
    node=choose_node(rows)
    if node is None: return None
    rid=uuid.uuid4().hex
    db.execute("INSERT INTO sandbox_resources(resource_id,run_id,state,node_id) VALUES(%s,%s,'provisioning',%s)",(rid,run_id,node))
    return rid,"provisioning",None


@dataclass(frozen=True)
class ProbeClaim:
    binding:NodeBinding
    worker:str
    epoch:int


class ClusterControl(ControlStore):
    def __init__(self,dsn,schema,identity):
        super().__init__(dsn,schema,identity)
        try: self.bindings=read_bindings(self.db)
        except BaseException: self.close();raise
        if not self.bindings: self.close();raise ValueError("node inventory missing")

    def route(self,rid,run_id):
        row=self.db.execute("""SELECT n.node_id,n.provider_id,n.health FROM sandbox_resources s JOIN sandbox_nodes n USING(node_id)
            WHERE s.resource_id=%s AND s.run_id=%s""",(rid,run_id)).fetchone()
        if not row: raise LeaseLost("unknown resource route")
        return row

    def claim(self,worker,ttl=30):
        if not worker or not 0<ttl<=3600: raise ValueError("invalid claim")
        with self.db.transaction():
            self.db.execute("""UPDATE sandbox_resources s SET state='draining',available_at=clock_timestamp()
                WHERE s.state='ready' AND EXISTS(SELECT 1 FROM runs r WHERE r.id=s.run_id AND r.state IN ('succeeded','failed','canceled'))
                AND NOT EXISTS(SELECT 1 FROM harness_operations o WHERE o.run_id=s.run_id AND o.state IN ('dispatching','running','unknown'))""")
            row=self.db.execute("""SELECT s.resource_id,s.run_id,s.state,s.identity FROM sandbox_resources s JOIN sandbox_nodes n USING(node_id)
                WHERE s.state IN ('provisioning','draining') AND s.available_at<=clock_timestamp()
                AND (s.claim_worker IS NULL OR s.claim_expiry<=clock_timestamp()) AND n.health='healthy' AND n.healthy_until>clock_timestamp()
                ORDER BY s.available_at,s.resource_id FOR UPDATE OF s SKIP LOCKED LIMIT 1""").fetchone()
            if not row: return None
            rid,run,state,identity=row
            epoch=self.db.execute("UPDATE sandbox_resources SET claim_worker=%s,claim_epoch=claim_epoch+1,claim_expiry=clock_timestamp()+%s*interval '1 second' WHERE resource_id=%s RETURNING claim_epoch",(worker,ttl,rid)).fetchone()[0]
            return Intent(rid,run,worker,epoch,"create" if state=="provisioning" else "destroy",identity)

    def claim_probe(self,worker,ttl=15):
        if not worker or not 0<ttl<=60: raise ValueError("invalid probe claim")
        with self.db.transaction():
            row=self.db.execute("""SELECT node_id,url,capacity,provider_id FROM sandbox_nodes WHERE next_probe<=clock_timestamp()
                AND (probe_worker IS NULL OR probe_expiry<=clock_timestamp()) ORDER BY next_probe,node_id FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
            if not row: return None
            b=NodeBinding(*row)
            epoch=self.db.execute("""UPDATE sandbox_nodes SET probe_worker=%s,probe_epoch=probe_epoch+1,
                probe_expiry=clock_timestamp()+%s*interval '1 second' WHERE node_id=%s RETURNING probe_epoch""",(worker,ttl,b.node_id)).fetchone()[0]
            return ProbeClaim(b,worker,epoch)

    def confirm_probe(self,claim,health,healthy_ttl=8,interval=1):
        if health not in ("healthy","unavailable","quarantined") or not 0<healthy_ttl<=60 or not 0<interval<=60: raise ValueError("invalid probe result")
        with self.db.transaction():
            row=self.db.execute("SELECT provider_id,probe_worker,probe_epoch FROM sandbox_nodes WHERE node_id=%s FOR UPDATE",(claim.binding.node_id,)).fetchone()
            if row!=(claim.binding.provider_id,claim.worker,claim.epoch) or not self.db.execute("SELECT probe_expiry>clock_timestamp() FROM sandbox_nodes WHERE node_id=%s",(claim.binding.node_id,)).fetchone()[0]: raise LostLease(claim)
            self.db.execute("""UPDATE sandbox_nodes SET health=%s,
                last_seen=CASE WHEN %s='healthy' THEN clock_timestamp() ELSE last_seen END,
                healthy_until=CASE WHEN %s='healthy' THEN clock_timestamp()+%s*interval '1 second' ELSE NULL END,
                next_probe=clock_timestamp()+%s*interval '1 second',probe_worker=NULL,probe_expiry=NULL WHERE node_id=%s""",(health,health,health,healthy_ttl,interval,claim.binding.node_id))

    def nodes(self):
        return [dict(zip(("node_id","provider_id","capacity","health","active","total"),row)) for row in self.db.execute("""SELECT n.node_id,n.provider_id,n.capacity,
            CASE WHEN n.health='healthy' AND n.healthy_until<=clock_timestamp() THEN 'stale' ELSE n.health END,
            count(s.resource_id) FILTER(WHERE s.state!='destroyed'),count(s.resource_id)
            FROM sandbox_nodes n LEFT JOIN sandbox_resources s USING(node_id) GROUP BY n.node_id ORDER BY n.node_id""").fetchall()]


def probe_one(control,tokens,worker,allow_http=False,after_probe=lambda:None,probe_fn=probe):
    claim=control.claim_probe(worker)
    if claim is None: return False
    health=probe_fn(claim.binding,tokens[claim.binding.node_id],allow_http)
    after_probe()
    try: control.confirm_probe(claim,health)
    except LostLease: pass
    return True
