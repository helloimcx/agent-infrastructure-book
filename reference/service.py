"""Runnable single-host reference: PostgreSQL, REST/SSE, independent workers."""
import argparse
import os
import time
import uuid

from agent_server import make_server, run_once
from pg_store import PgStore, initialize

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("init","api","worker"),required=True)
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--container-bind",action="store_true")
    args=p.parse_args()
    dsn=os.environ.get("AGENT_PG_DSN")
    if not dsn: p.error("set AGENT_PG_DSN")
    if args.role=="init":
        initialize(dsn)
        return
    if args.role=="api":
        token=os.environ.get("AGENT_DEMO_TOKEN")
        if not token: p.error("set AGENT_DEMO_TOKEN")
        with make_server(dsn,token,args.port,store_factory=PgStore,
                         bind_host="0.0.0.0" if args.container_bind else "127.0.0.1") as server:
            try: server.serve_forever()
            except KeyboardInterrupt: pass
    else:
        worker=uuid.uuid4().hex
        try:
            while True:
                if not run_once(dsn,worker,store_factory=lambda dsn,clock:PgStore(dsn)):
                    time.sleep(.15)
        except KeyboardInterrupt: pass

if __name__=="__main__": main()
