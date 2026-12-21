"""Read-only Cell metadata checkpoint and cold-restore comparison.

No backup creation, credential export, external effects, or automatic resume.
Use the existing restricted observer principal on the source and an isolated clone.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from contextlib import closing

from pg_store import open_db
from secure_cell_db import assert_login
from tenant_contract import schema_for

VERSION = 1
MAX_ROWS = 10000
# Fixed metadata columns only; no goals, history, content, secrets or receipt logs.
TABLES = (
    ("runs","id,state,epoch,seq,created_at,expiry","id"),
    ("run_events","run_id,seq,kind,epoch,created_at","run_id,seq"),
    ("checkpoints","run_id,phase,profile_version","run_id"),
    ("usage_ledger","request_id,run_id,epoch,state,applied,total_tokens","request_id"),
    ("model_capabilities","request_id,run_id,epoch,generation,state,issued_at,consumed_at,completed_at,expires_at","request_id"),
    ("harness_operations","operation_id,run_id,round_no,position,digest,state,execution_id","operation_id"),
    ("execution_inputs","operation_id,digest","operation_id"),
    ("command_receipts","operation_id,execution_id,container_id,provider_state,exit_code,oom,truncated","operation_id"),
    ("sandbox_resources","resource_id,run_id,state,identity,node_id,claim_epoch","resource_id"),
    ("sandbox_nodes","node_id,health,healthy_until,capacity","node_id"),
    ("provider_transport_deferrals","operation_id,count","operation_id"),
    ("reconciliation_cases","run_id,parked_epoch,revision,kind,status,decision_id,action","run_id,parked_epoch"),
    ("reconciliation_snapshots","run_id,parked_epoch,revision,kind","run_id,parked_epoch,revision"),
)
CHECKS = {
    "nonterminal_runs": "SELECT count(*) FROM runs WHERE state NOT IN ('succeeded','failed','canceled')",
    "active_leases": "SELECT count(*) FROM runs WHERE expiry IS NOT NULL",
    "unsettled_usage": "SELECT count(*) FROM usage_ledger WHERE state<>'known' OR NOT applied",
    "live_capabilities": "SELECT count(*) FROM model_capabilities WHERE state IN ('issued','consumed')",
    "unresolved_operations": "SELECT count(*) FROM harness_operations WHERE state NOT IN ('completed','canceled')",
    "live_resources": "SELECT count(*) FROM sandbox_resources WHERE state<>'destroyed'",
    "open_cases": "SELECT count(*) FROM reconciliation_cases WHERE status='open'",
    "missing_checkpoints": """SELECT count(*) FROM runs r LEFT JOIN checkpoints c ON c.run_id=r.id
        WHERE c.run_id IS NULL""",
    "event_sequence_mismatch": """SELECT count(*) FROM runs r LEFT JOIN
        (SELECT run_id,count(*) AS n,min(seq) AS lo,max(seq) AS hi,max(epoch) AS latest_epoch
         FROM run_events GROUP BY run_id) e ON e.run_id=r.id
        WHERE r.seq<1 OR coalesce(e.n,0)<>r.seq OR e.lo IS DISTINCT FROM 1::bigint
           OR e.hi IS DISTINCT FROM r.seq OR e.latest_epoch>r.epoch""",
    "missing_case_revision": """SELECT count(*) FROM reconciliation_cases c
        LEFT JOIN reconciliation_snapshots s ON s.run_id=c.run_id AND s.parked_epoch=c.parked_epoch
          AND s.revision=c.revision AND s.kind=c.kind WHERE s.run_id IS NULL""",
}

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,
                      default=str,allow_nan=False).encode("utf-8")

def fingerprint(rows):
    if len(rows)>MAX_ROWS:
        raise ValueError("bounded lab row limit exceeded")
    digest=hashlib.sha256()
    for row in rows:
        data=canonical(row)
        digest.update(len(data).to_bytes(8,"big"))
        digest.update(data)
    return {"rows":len(rows),"sha256":digest.hexdigest()}

def collect(db,tenant):
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL TIME ZONE 'UTC'")
        tables={}
        for table,cols,order in TABLES:
            rows=db.execute(f"SELECT {cols} FROM {table} ORDER BY {order} LIMIT {MAX_ROWS+1}").fetchall()
            tables[table]=fingerprint(rows)
        checks={name:db.execute(query).fetchone()[0] for name,query in CHECKS.items()}
        return {"version":VERSION,"tenant":tenant,"scope":"cell_metadata_only",
                "tables":tables,"checks":checks,
                "metadata_quiescent":not any(checks.values())}

def compare(source,restored):
    # Equality is only about the covered fields, not backup completeness.
    if not isinstance(source,dict) or not isinstance(restored,dict):
        raise ValueError("invalid metadata manifest")
    required={"version","tenant","scope","tables","checks","metadata_quiescent"}
    if set(source)!=required or set(restored)!=required:
        raise ValueError("manifest field mismatch")
    for m in (source,restored):
        if m["version"]!=VERSION or m["scope"]!="cell_metadata_only":
            raise ValueError("unsupported manifest")
        if (not isinstance(m["tables"],dict) or not isinstance(m["checks"],dict)
                or set(m["tables"])!={t[0] for t in TABLES} or set(m["checks"])!=set(CHECKS)):
            raise ValueError("incomplete manifest")
        schema_for(m["tenant"])
        for t in m["tables"].values():
            if (not isinstance(t,dict) or set(t)!={"rows","sha256"} or type(t["rows"]) is not int
                    or not 0<=t["rows"]<=MAX_ROWS or not isinstance(t["sha256"],str)
                    or not re.fullmatch("[a-f0-9]{64}",t["sha256"])):
                raise ValueError("invalid table fingerprint")
        if any(type(n) is not int or n<0 for n in m["checks"].values()):
            raise ValueError("invalid check count")
        if type(m["metadata_quiescent"]) is not bool or m["metadata_quiescent"]!=(not any(m["checks"].values())):
            raise ValueError("inconsistent quiescence")
    if source["tenant"]!=restored["tenant"]:
        raise ValueError("different cells")
    changed=sorted(t for t in source["tables"] if source["tables"][t]!=restored["tables"][t])
    changed_checks=sorted(k for k in CHECKS if source["checks"][k]!=restored["checks"][k])
    return {"metadata_match":not changed and not changed_checks and
            source["metadata_quiescent"]==restored["metadata_quiescent"],
            "changed_tables":changed,"changed_checks":changed_checks,
            "source_metadata_quiescent":source["metadata_quiescent"],
            "restored_metadata_quiescent":restored["metadata_quiescent"],
            "automatic_resume_authorized":False}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compare",metavar="SOURCE_JSON")
    args=p.parse_args()
    try:
        tenant=os.environ["AGENT_TENANT"]
        with closing(open_db(os.environ["AGENT_PG_DSN"],schema_for(tenant))) as db:
            assert_login(db,tenant,"observer")
            current=collect(db,tenant)
        if args.compare:
            if args.compare=="-":
                source=json.loads(sys.stdin.read(65537))
            else:
                with open(args.compare,encoding="utf-8") as f:
                    source=json.loads(f.read(65537))
            result=compare(source,current)
            print(json.dumps(result,sort_keys=True))
            return 0 if result["metadata_match"] else 2
        print(json.dumps(current,sort_keys=True))
        return 0
    except Exception:
        # Do not expose database DSNs, SQL diagnostics, or raw metadata.
        p.exit(1,"metadata audit unavailable or incomplete\n")

if __name__=="__main__":
    raise SystemExit(main())
