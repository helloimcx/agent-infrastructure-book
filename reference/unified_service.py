"""Unified reference CLI; defaults to scripted model and database-backed fixture."""
import argparse
import os
import time
import uuid
from contextlib import closing, ExitStack

from agent_server import make_server
from unified_store import Profile, UnifiedStore, PgFixture, initialize_unified
from unified_worker import ScriptedModel, ChatModel, step

def profile_from_env():
    mode=os.getenv("AGENT_MODEL_MODE","scripted")
    provider=os.getenv("AGENT_PROVIDER_MODE","fixture")
    ref="fixture"
    if provider=="e2b":
        ref="e2b-fixed-probe-v1:"+os.environ["AGENT_SANDBOX_ID"]+":"+os.environ["AGENT_PROBE_NAMESPACE"]
    return Profile(mode=mode,base_url=os.getenv("AGENT_MODEL_BASE_URL","") if mode=="chat" else "",
        model=os.environ["AGENT_MODEL_NAME"] if mode=="chat" else "scripted-v1",
        credential_ref=os.environ["AGENT_MODEL_CREDENTIAL_REF"] if mode=="chat" else "none",
        max_calls=int(os.getenv("AGENT_MODEL_MAX_CALLS","2")),
        token_threshold=int(os.getenv("AGENT_MODEL_REPORTED_TOKEN_LIMIT","10000")),
        provider_mode=provider,provider_ref=ref)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("init","api","worker"),required=True)
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--container-bind",action="store_true")
    p.add_argument("--confirm-live",action="store_true")
    args=p.parse_args()
    dsn=os.environ.get("AGENT_PG_DSN")
    if not dsn: p.error("set AGENT_PG_DSN")
    profile=profile_from_env()
    schema=os.getenv("AGENT_UNIFIED_SCHEMA","agent_unified")
    if args.role=="init":
        initialize_unified(dsn,profile,schema)
        return
    if args.role=="api":
        token=os.environ.get("AGENT_DEMO_TOKEN")
        if not token: p.error("set AGENT_DEMO_TOKEN")
        with make_server(dsn,token,args.port,store_factory=lambda path:UnifiedStore(path,profile,schema),
                         bind_host="0.0.0.0" if args.container_bind else "127.0.0.1") as server:
            try: server.serve_forever()
            except KeyboardInterrupt: pass
        return
    if (profile.mode=="chat" or profile.provider_mode=="e2b") and not args.confirm_live:
        p.error("explicit --confirm-live required for external providers")
    model=ChatModel(profile.base_url,os.environ["AGENT_MODEL_API_KEY"],profile.model) if profile.mode=="chat" else ScriptedModel()
    with ExitStack() as stack:
        store=stack.enter_context(closing(UnifiedStore(dsn,profile,schema)))
        if profile.provider_mode=="fixture":
            provider=stack.enter_context(closing(PgFixture(dsn,schema)))
        else:
            from e2b_operation_provider import E2BOperationProvider
            provider=E2BOperationProvider(os.environ["AGENT_SANDBOX_ID"],os.environ["AGENT_PROBE_NAMESPACE"])
            provider.check()
        worker=uuid.uuid4().hex
        try:
            while True:
                if not step(store,model,provider,worker): time.sleep(.15)
        except KeyboardInterrupt: pass

if __name__=="__main__": main()
