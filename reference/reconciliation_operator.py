"""Explicit, idempotent decisions against an exact durable case revision."""
import argparse
import json
import os
from contextlib import closing
from psycopg.rows import dict_row
from pg_store import open_db
from secure_cell_db import assert_login
from tenant_contract import schema_for

def approve(dsn,tenant,rid,epoch,revision,decision,action,evidence_ref):
    with closing(open_db(dsn,schema_for(tenant))) as db:
        assert_login(db,tenant,"recovery")
        return db.execute("SELECT approve_reconciliation(%s,%s,%s,%s,%s,%s)",(rid,epoch,revision,decision,action,evidence_ref)).fetchone()[0]

def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest="command",required=True);sub.add_parser("list")
    a=sub.add_parser("approve")
    for arg in ("run-id","decision-id","evidence-ref"):a.add_argument("--"+arg,required=True)
    for arg in ("epoch","revision"):a.add_argument("--"+arg,type=int,required=True)
    a.add_argument("--action",choices=("abort_model","lookup_command"),required=True)
    args=p.parse_args();dsn=os.environ["AGENT_PG_DSN"];tenant=os.environ["AGENT_TENANT"]
    try:
        if args.command=="list":
            with closing(open_db(dsn,schema_for(tenant))) as db:
                assert_login(db,tenant,"recovery");db.row_factory=dict_row
                print(json.dumps(db.execute("SELECT * FROM reconciliation_cases WHERE status='open' ORDER BY created_at LIMIT 100").fetchall(),default=str))
        else:print(json.dumps({"applied":approve(dsn,tenant,args.run_id,args.epoch,args.revision,args.decision_id,args.action,args.evidence_ref)}))
    except Exception:raise SystemExit("operation rejected or unavailable; re-read case before retrying")

if __name__=="__main__":main()
