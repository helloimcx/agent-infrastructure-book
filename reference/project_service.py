"""Independent project CLI. Local Compose is default; E2B/chat require explicit opt-in."""
import argparse
import json
import os
import time
import uuid
from contextlib import closing, ExitStack

from agent_server import make_server
from pg_store import open_db
from project_journal import ProjectJournal
from project_provider import E2BProjectProvider
from project_store import ProjectProfile, ProjectStore, initialize_project
from project_worker import ProjectScriptedModel, ProjectChatModel, step


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",required=True,choices=("init","api","worker","reconcile"))
    p.add_argument("--container-bind",action="store_true")
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--confirm-live",action="store_true")
    p.add_argument("--run-id")
    p.add_argument("--expected-epoch",type=int)
    p.add_argument("--reason")
    args=p.parse_args()
    dsn=os.environ["AGENT_PG_DSN"]
    schema=os.getenv("AGENT_PROJECT_SCHEMA","agent_project")
    if args.role in ("init","worker"):
        provider_mode=os.getenv("AGENT_PROJECT_PROVIDER","local")
        mode=os.getenv("AGENT_MODEL_MODE","scripted")
        if provider_mode not in ("local","e2b") or mode not in ("scripted","chat"):
            p.error("unknown provider/model mode")
        if (provider_mode=="e2b" or mode=="chat") and not args.confirm_live:
            p.error("--confirm-live required for remote services")
        with ExitStack() as stack:
            if provider_mode=="local":
                provider=stack.enter_context(closing(ProjectJournal(os.getenv("AGENT_PROJECT_SPOOL","/spool"))))
                identity="project:"+provider.identity
            else:
                provider=E2BProjectProvider(os.environ["AGENT_E2B_SANDBOX_ID"],os.environ["AGENT_E2B_JOURNAL_ID"])
                provider.check()
                identity=provider.identity
            profile=ProjectProfile(provider_ref=identity,mode=mode,
                base_url=os.environ["AGENT_MODEL_BASE_URL"] if mode=="chat" else "",
                model=os.environ["AGENT_MODEL_NAME"] if mode=="chat" else "scripted-v1",
                credential_ref=os.environ["AGENT_MODEL_CREDENTIAL_REF"] if mode=="chat" else "none",
                max_calls=int(os.getenv("AGENT_MODEL_MAX_CALLS","10")),
                token_threshold=int(os.getenv("AGENT_MODEL_REPORTED_TOKEN_LIMIT","10000")))
            if args.role=="init":
                initialize_project(dsn,profile,schema)
                return
            store=stack.enter_context(closing(ProjectStore(dsn,profile,schema)))
            model=ProjectChatModel(profile.base_url,os.environ["AGENT_MODEL_API_KEY"],profile.model) if mode=="chat" else ProjectScriptedModel()
            worker=uuid.uuid4().hex
            while True:
                if not step(store,model,provider,worker):
                    time.sleep(.1)
        return
    with closing(open_db(dsn,schema)) as db:
        configuration=db.execute("SELECT config FROM unified_profile WHERE id=1").fetchone()[0]
    profile=ProjectProfile(**json.loads(configuration))
    if args.role=="reconcile":
        if not args.run_id or args.expected_epoch is None or not args.reason:
            p.error("reconcile requires --run-id --expected-epoch --reason")
        with closing(ProjectStore(dsn,profile,schema)) as store:
            print("aborted" if store.abort_parked(args.run_id,args.expected_epoch,args.reason) else "already aborted")
        return
    with make_server(dsn,os.environ["AGENT_DEMO_TOKEN"],args.port,
        store_factory=lambda path:ProjectStore(path,profile,schema),
        bind_host="0.0.0.0" if args.container_bind else "127.0.0.1") as server:
        server.serve_forever()


if __name__=="__main__":
    main()
