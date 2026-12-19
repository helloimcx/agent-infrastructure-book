"""Discover and revise durable cases; never execute a recovery action."""
import argparse
import os
import time
from contextlib import closing
from pg_store import open_db
from secure_cell_db import assert_login
from tenant_contract import schema_for

def discover(dsn,tenant,limit=25):
    with closing(open_db(dsn,schema_for(tenant))) as db:
        assert_login(db,tenant,"reconciler")
        return db.execute("SELECT discover_reconciliations(%s)",(limit,)).fetchone()[0]

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--once",action="store_true");p.add_argument("--limit",type=int,default=25);a=p.parse_args()
    if not 1<=a.limit<=100:p.error("limit must be 1..100")
    while True:
        count=discover(os.environ["AGENT_PG_DSN"],os.environ["AGENT_TENANT"],a.limit)
        if a.once:print(count);break
        time.sleep(.5)
