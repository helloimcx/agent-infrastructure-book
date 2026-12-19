"""Dedicated metadata-only observer and narrowly authorized reconciliation transitions."""
from contextlib import closing
from psycopg import sql
from pg_store import open_db
from secure_cell_db import ensure_role,grant_tables,role_for

# The evidence is deliberately data-minimal: no history, payload, output, logs,
# response ID, provider URL, token digest, key, or free-form reason.
EVIDENCE="""CREATE OR REPLACE FUNCTION reconciliation_evidence(p_rid text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path TO pg_catalog, {schema}, pg_temp AS $$
 SELECT jsonb_build_object(
   'phase',c.phase,'profile',c.profile_version,'event_seq',r.seq,
   'cancel_seen',EXISTS(SELECT 1 FROM run_events e WHERE e.run_id=r.id AND e.kind='cancel_requested'),
   'usage',coalesce((SELECT jsonb_agg(jsonb_build_object('request_id',u.request_id,'epoch',u.epoch,
       'state',u.state,'applied',u.applied,'tokens',u.total_tokens,'capability_state',m.state)
       ORDER BY u.request_id) FROM usage_ledger u LEFT JOIN model_capabilities m USING(request_id)
       WHERE u.run_id=r.id),'[]'::jsonb),
   'operations',coalesce((SELECT jsonb_agg(jsonb_build_object('operation_id',o.operation_id,'state',o.state,
       'intent_digest',o.digest,'snapshot_digest',i.digest,'execution_id',o.execution_id,
       'provider_state',q.provider_state,'tool',w.tool_name,'deferrals',coalesce(d.count,0))
       ORDER BY o.round_no,o.position) FROM harness_operations o
       LEFT JOIN execution_inputs i USING(operation_id) LEFT JOIN workspace_intents w USING(operation_id)
       LEFT JOIN command_receipts q USING(operation_id) LEFT JOIN provider_transport_deferrals d USING(operation_id)
       WHERE o.run_id=r.id),'[]'::jsonb),
   'sandbox',(SELECT jsonb_build_object('resource_id',s.resource_id,'state',s.state,'node_id',s.node_id,'identity',s.identity)
       FROM sandbox_resources s WHERE s.run_id=r.id))
 FROM runs r JOIN checkpoints c ON c.run_id=r.id WHERE r.id=p_rid
$$"""

DISCOVER="""CREATE OR REPLACE FUNCTION discover_reconciliations(p_limit integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog, {schema}, pg_temp AS $$
DECLARE item record; ev jsonb; v_kind text; rev integer; n integer:=0;
BEGIN
 IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 THEN RAISE EXCEPTION 'invalid batch'; END IF;
 FOR item IN SELECT r.id,r.epoch FROM runs r
    LEFT JOIN reconciliation_cases c ON c.run_id=r.id AND c.parked_epoch=r.epoch
    WHERE r.state='needs_reconciliation' AND (c.run_id IS NULL OR
       (c.status='open' AND c.evidence IS DISTINCT FROM reconciliation_evidence(r.id)))
    ORDER BY r.created_at,r.id LIMIT p_limit FOR UPDATE OF r SKIP LOCKED
 LOOP
    ev:=reconciliation_evidence(item.id);
    IF ev IS NULL THEN RAISE EXCEPTION 'missing checkpoint'; END IF;
    v_kind:=CASE WHEN ev->>'phase' IN ('first_model','final_model') THEN 'model_uncertain'
        WHEN ev->>'phase'='tool' AND EXISTS(SELECT 1 FROM jsonb_array_elements(ev->'operations') o
            WHERE o->>'state'='unknown' AND o->>'tool'='workspace_run_command') THEN 'command_uncertain'
        ELSE 'other_parked' END;
    INSERT INTO reconciliation_cases(run_id,parked_epoch,kind,evidence)
       VALUES(item.id,item.epoch,v_kind,ev)
       ON CONFLICT(run_id,parked_epoch) DO UPDATE SET evidence=excluded.evidence,kind=excluded.kind,
           revision=reconciliation_cases.revision+1,updated_at=clock_timestamp()
       WHERE reconciliation_cases.status='open' AND reconciliation_cases.evidence IS DISTINCT FROM excluded.evidence
       RETURNING revision INTO rev;
    IF FOUND THEN
       INSERT INTO reconciliation_snapshots(run_id,parked_epoch,revision,kind,evidence)
          VALUES(item.id,item.epoch,rev,v_kind,ev);
       n:=n+1;
    END IF;
 END LOOP;
 RETURN n;
END $$"""

DECIDE="""CREATE OR REPLACE FUNCTION approve_reconciliation(p_rid text,p_epoch bigint,p_revision integer,
    p_decision text,p_action text,p_ref text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog, {schema}, pg_temp AS $$
DECLARE rr record; c reconciliation_cases%ROWTYPE; oid text; next_seq bigint;
BEGIN
 IF p_rid IS NULL OR p_rid !~ '^[a-f0-9]+$' OR length(p_rid)<>32
    OR p_epoch IS NULL OR p_epoch<1 OR p_revision IS NULL OR p_revision<1
    OR p_decision IS NULL OR p_decision !~ '^[a-f0-9]+$' OR length(p_decision)<>32
    OR p_ref IS NULL OR p_ref !~ '^[a-f0-9]+$' OR length(p_ref)<>64
    OR p_action IS NULL OR p_action NOT IN ('abort_model','lookup_command') THEN
    RAISE EXCEPTION 'invalid decision';
 END IF;
 -- Lock Run first, matching the existing Worker/Control transaction order.
 SELECT state,epoch,worker,expiry INTO rr FROM runs WHERE id=p_rid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'case not found'; END IF;
 SELECT * INTO c FROM reconciliation_cases WHERE run_id=p_rid AND parked_epoch=p_epoch FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'case not found'; END IF;
 IF c.status='approved' AND (c.revision,c.decision_id,c.action,c.evidence_ref,c.decided_by)
     IS NOT DISTINCT FROM (p_revision,p_decision,p_action,p_ref,session_user::text) THEN RETURN false; END IF;
 -- Serialize an outstanding late usage/capability settlement before the revision check.
 PERFORM 1 FROM usage_ledger WHERE run_id=p_rid ORDER BY request_id FOR UPDATE;
 PERFORM 1 FROM model_capabilities WHERE run_id=p_rid ORDER BY request_id FOR UPDATE;
 IF c.status<>'open' OR c.revision<>p_revision OR rr.state<>'needs_reconciliation'
    OR rr.epoch<>p_epoch OR rr.worker IS NOT NULL OR rr.expiry IS NOT NULL
    OR c.evidence IS DISTINCT FROM reconciliation_evidence(p_rid) THEN RAISE EXCEPTION 'stale case'; END IF;
 IF p_action='abort_model' THEN
    IF c.kind<>'model_uncertain'
       OR NOT EXISTS(SELECT 1 FROM usage_ledger WHERE run_id=p_rid AND (state<>'known' OR NOT applied))
       OR EXISTS(SELECT 1 FROM harness_operations WHERE run_id=p_rid AND state IN ('planned','dispatching','running','unknown')) THEN
       RAISE EXCEPTION 'model abort not eligible';
    END IF;
    -- Preserve all usage/capability evidence; no cancellation of an upstream effect.
    UPDATE runs SET state='canceled',result='Operator terminated uncertain model call; usage retained.',seq=seq+1
       WHERE id=p_rid RETURNING seq INTO next_seq;
 ELSE
    IF c.kind<>'command_uncertain'
       OR EXISTS(SELECT 1 FROM usage_ledger WHERE run_id=p_rid AND (state<>'known' OR NOT applied))
       OR EXISTS(SELECT 1 FROM run_events WHERE run_id=p_rid AND kind='cancel_requested')
       OR EXISTS(SELECT 1 FROM harness_operations WHERE run_id=p_rid AND state IN ('planned','dispatching','running','canceled'))
       OR (SELECT count(*) FROM harness_operations WHERE run_id=p_rid AND state='unknown')<>1
       OR NOT EXISTS(SELECT 1 FROM sandbox_resources WHERE run_id=p_rid AND state='ready') THEN
       RAISE EXCEPTION 'command lookup not eligible';
    END IF;
    SELECT o.operation_id INTO oid FROM harness_operations o
        JOIN workspace_intents w USING(operation_id) JOIN execution_inputs i USING(operation_id)
        WHERE o.run_id=p_rid AND o.state='unknown' AND w.tool_name='workspace_run_command';
    IF NOT FOUND THEN RAISE EXCEPTION 'missing immutable command snapshot'; END IF;
    -- Never rewind to planned; the next claim must use the original lookup.
    UPDATE harness_operations SET state='dispatching',available_at=clock_timestamp() WHERE operation_id=oid;
    UPDATE checkpoints SET available_at=clock_timestamp() WHERE run_id=p_rid;
    UPDATE runs SET state='queued',seq=seq+1 WHERE id=p_rid RETURNING seq INTO next_seq;
 END IF;
 INSERT INTO run_events(run_id,seq,kind,epoch) VALUES(p_rid,next_seq,
    CASE p_action WHEN 'abort_model' THEN 'operator_model_abort' ELSE 'operator_command_lookup' END,p_epoch);
 UPDATE reconciliation_cases SET status='approved',decision_id=p_decision,action=p_action,evidence_ref=p_ref,
    decided_by=session_user::text,decided_at=clock_timestamp(),updated_at=clock_timestamp()
    WHERE run_id=p_rid AND parked_epoch=p_epoch;
 RETURN true;
END $$"""


METADATA={
    "runs":"id,state,epoch,seq,created_at,expiry",
    "run_events":"run_id,seq,kind,epoch,created_at",
    "checkpoints":"run_id,phase,profile_version",
    "usage_ledger":"request_id,run_id,epoch,state,applied,total_tokens",
    "model_capabilities":"request_id,run_id,epoch,generation,state,issued_at,consumed_at,completed_at,expires_at",
    "harness_operations":"operation_id,run_id,round_no,position,digest,state,execution_id",
    "execution_inputs":"operation_id,digest",
    "command_receipts":"operation_id,execution_id,container_id,provider_state,exit_code,oom,truncated",
    "sandbox_resources":"resource_id,run_id,state,identity,node_id,claim_epoch",
    "sandbox_nodes":"node_id,health,healthy_until,capacity",
    "provider_transport_deferrals":"operation_id,count",
}

def initialize_observability(dsn,cell,observer_password,controller_password,operator_password):
    if len({observer_password,controller_password,operator_password})!=3:raise ValueError("distinct credentials")
    with closing(open_db(dsn,cell.schema)) as db,db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext('agent-book:security-bootstrap')::bigint)")
        db.execute("SET LOCAL password_encryption='scram-sha-256'")
        db.execute("""CREATE TABLE IF NOT EXISTS reconciliation_cases(
            run_id text NOT NULL REFERENCES runs(id),parked_epoch bigint NOT NULL,
            revision integer NOT NULL DEFAULT 1 CHECK(revision>0),
            kind text NOT NULL CHECK(kind IN ('model_uncertain','command_uncertain','other_parked')),
            evidence jsonb NOT NULL,status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','approved')),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            decision_id text UNIQUE,action text CHECK(action IN ('abort_model','lookup_command')),evidence_ref text,
            decided_by text,decided_at timestamptz,PRIMARY KEY(run_id,parked_epoch),
            CHECK((status='approved')=(decision_id IS NOT NULL AND action IS NOT NULL AND evidence_ref IS NOT NULL
                 AND decided_by IS NOT NULL AND decided_at IS NOT NULL)))""")
        db.execute("""CREATE TABLE IF NOT EXISTS reconciliation_snapshots(
            run_id text NOT NULL,parked_epoch bigint NOT NULL,revision integer NOT NULL,
            kind text NOT NULL,evidence jsonb NOT NULL,observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(run_id,parked_epoch,revision),
            FOREIGN KEY(run_id,parked_epoch) REFERENCES reconciliation_cases(run_id,parked_epoch))""")
        db.execute("CREATE INDEX IF NOT EXISTS runs_parked_idx ON runs(created_at,id) WHERE state='needs_reconciliation'")
        obs=role_for(cell.tenant,"observer");ctl=role_for(cell.tenant,"reconciler");op=role_for(cell.tenant,"recovery")
        runtime=role_for(cell.tenant,"runtime")
        database=db.execute("SELECT current_database()").fetchone()[0]
        for role,pw in ((obs,observer_password),(ctl,controller_password),(op,operator_password)):
            ensure_role(db,role,pw)
            db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database),sql.Identifier(role)))
            db.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(cell.schema),sql.Identifier(role)))
        for table in ("reconciliation_cases","reconciliation_snapshots"):
            db.execute(sql.SQL("REVOKE ALL ON {}.{} FROM PUBLIC,{}").format(sql.Identifier(cell.schema),sql.Identifier(table),sql.Identifier(runtime)))
        for table,cols in METADATA.items():
            grant_tables(db,cell.schema,obs,"SELECT ("+cols+")",(table,))
        grant_tables(db,cell.schema,obs,"SELECT",("reconciliation_cases","reconciliation_snapshots"))
        grant_tables(db,cell.schema,op,"SELECT",("reconciliation_cases","reconciliation_snapshots"))
        for ddl in (EVIDENCE,DISCOVER,DECIDE):
            db.execute(sql.SQL(ddl).format(schema=sql.Identifier(cell.schema)))
        for name,args,role in (
            ("reconciliation_evidence","text",None),
            ("discover_reconciliations","integer",ctl),
            ("approve_reconciliation","text,bigint,integer,text,text,text",op)):
            fn=sql.SQL("{}.{}({})").format(sql.Identifier(cell.schema),sql.Identifier(name),sql.SQL(args))
            db.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(fn))
            if role:db.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(fn,sql.Identifier(role)))
