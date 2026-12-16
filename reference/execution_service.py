"""Standalone execution reference API/worker; scripted model, no external LLM."""
import argparse
import json
import os
import time
import uuid
from contextlib import closing

from agent_server import make_server
from execution_journal import Journal
from execution_store import ExecutionProfile, ExecutionStore, initialize_execution
from execution_worker import ExecutionScriptedModel, step
from pg_store import open_db


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("init","api","worker","reconcile"),required=True)
    p.add_argument("--container-bind",action="store_true")
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--run-id")
    p.add_argument("--expected-epoch",type=int)
    p.add_argument("--reason")
    args=p.parse_args()
    dsn=os.environ["AGENT_PG_DSN"]
    schema=os.getenv("AGENT_EXECUTION_SCHEMA","agent_execution")
    directory=os.getenv("AGENT_EXECUTION_SPOOL","/spool")
    if args.role in ("init","worker"):
        with closing(Journal(directory)) as journal:
            profile=ExecutionProfile(provider_ref="calculator:"+journal.identity,
                max_calls=int(os.getenv("AGENT_MODEL_MAX_CALLS","8")),
                token_threshold=int(os.getenv("AGENT_MODEL_REPORTED_TOKEN_LIMIT","10000")))
            if args.role=="init":
                initialize_execution(dsn,profile,schema)
                return
            with closing(ExecutionStore(dsn,profile,schema)) as store:
                worker=uuid.uuid4().hex
                model=ExecutionScriptedModel()
                while True:
                    if not step(store,model,journal,worker):
                        time.sleep(.1)
        return
    # The API and operator do not need the executor's volume.
    with closing(open_db(dsn,schema)) as db:
        configuration=db.execute("SELECT config FROM unified_profile WHERE id=1").fetchone()[0]
    profile=ExecutionProfile(**json.loads(configuration))
    if args.role=="reconcile":
        if not args.run_id or args.expected_epoch is None or not args.reason:
            p.error("reconcile requires --run-id --expected-epoch --reason")
        with closing(ExecutionStore(dsn,profile,schema)) as store:
            print("aborted" if store.abort_parked(args.run_id,args.expected_epoch,args.reason) else "already aborted")
        return
    token=os.environ["AGENT_DEMO_TOKEN"]
    with make_server(dsn,token,args.port,store_factory=lambda path:ExecutionStore(path,profile,schema),
                     bind_host="0.0.0.0" if args.container_bind else "127.0.0.1") as server:
        server.serve_forever()


if __name__=="__main__":
    main()
