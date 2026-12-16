"""Unified reference CLI; defaults to scripted model and database-backed fixture."""
import argparse
import os
import time
import uuid
from contextlib import closing, ExitStack

from agent_server import make_server
from unified_store import Profile, UnifiedStore, PgFixture, initialize_unified
from unified_worker import ScriptedModel, ChatModel, step

def profile_from_env(harness=False,workspace=False):
    mode=os.getenv("AGENT_MODEL_MODE","scripted")
    provider=os.getenv("AGENT_PROVIDER_MODE","fixture")
    ref="fixture"
    if provider=="e2b":
        ref="e2b-fixed-probe-v1:"+os.environ["AGENT_SANDBOX_ID"]+":"+os.environ["AGENT_PROBE_NAMESPACE"]
    profile_class = Profile
    if workspace:
        from workspace_store import WorkspaceProfile
        profile_class = WorkspaceProfile
    elif harness:
        from harness_store import HarnessProfile
        profile_class = HarnessProfile
    return profile_class(mode=mode,base_url=os.getenv("AGENT_MODEL_BASE_URL","") if mode=="chat" else "",
        model=os.environ["AGENT_MODEL_NAME"] if mode=="chat" else "scripted-v1",
        credential_ref=os.environ["AGENT_MODEL_CREDENTIAL_REF"] if mode=="chat" else "none",
        max_calls=int(os.getenv("AGENT_MODEL_MAX_CALLS","6" if harness or workspace else "2")),
        token_threshold=int(os.getenv("AGENT_MODEL_REPORTED_TOKEN_LIMIT","10000")),
        provider_mode=provider,provider_ref=ref)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("init","api","worker","reconcile"),required=True)
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--container-bind",action="store_true")
    p.add_argument("--confirm-live",action="store_true")
    group=p.add_mutually_exclusive_group()
    group.add_argument("--harness",action="store_true",help="bounded multi-round fixture harness")
    group.add_argument("--workspace",action="store_true",help="transactional text workspace harness")
    p.add_argument("--run-id")
    p.add_argument("--expected-epoch",type=int)
    p.add_argument("--reason")
    args=p.parse_args()
    dsn=os.environ.get("AGENT_PG_DSN")
    if not dsn: p.error("set AGENT_PG_DSN")
    profile=profile_from_env(args.harness,args.workspace)
    schema=os.getenv("AGENT_UNIFIED_SCHEMA","agent_workspace" if args.workspace else ("agent_harness" if args.harness else "agent_unified"))
    store_class,initialize,scripted,chat,drive=UnifiedStore,initialize_unified,ScriptedModel,ChatModel,step
    if args.workspace:
        from workspace_store import WorkspaceStore, initialize_workspace
        from workspace_worker import WorkspaceScriptedModel, WorkspaceChatModel, step as workspace_step
        store_class,initialize,scripted,chat,drive=WorkspaceStore,initialize_workspace,WorkspaceScriptedModel,WorkspaceChatModel,workspace_step
    elif args.harness:
        from harness_store import HarnessStore, initialize_harness
        from harness_worker import HarnessScriptedModel, HarnessChatModel, step as harness_step
        store_class,initialize,scripted,chat,drive=HarnessStore,initialize_harness,HarnessScriptedModel,HarnessChatModel,harness_step
    if args.role=="init":
        initialize(dsn,profile,schema)
        return
    if args.role=="reconcile":
        if not args.workspace or not args.run_id or args.expected_epoch is None or not args.reason:
            p.error("workspace reconcile requires --workspace --run-id --expected-epoch --reason")
        with closing(store_class(dsn,profile,schema)) as store:
            changed=store.abort_parked(args.run_id,args.expected_epoch,args.reason)
            print("aborted" if changed else "already aborted")
        return
    if args.role=="api":
        token=os.environ.get("AGENT_DEMO_TOKEN")
        if not token: p.error("set AGENT_DEMO_TOKEN")
        with make_server(dsn,token,args.port,store_factory=lambda path:store_class(path,profile,schema),
                         bind_host="0.0.0.0" if args.container_bind else "127.0.0.1") as server:
            try: server.serve_forever()
            except KeyboardInterrupt: pass
        return
    if (profile.mode=="chat" or profile.provider_mode=="e2b") and not args.confirm_live:
        p.error("explicit --confirm-live required for external providers")
    model=chat(profile.base_url,os.environ["AGENT_MODEL_API_KEY"],profile.model) if profile.mode=="chat" else scripted()
    with ExitStack() as stack:
        store=stack.enter_context(closing(store_class(dsn,profile,schema)))
        if args.workspace:
            provider=None
        elif profile.provider_mode=="fixture":
            provider=stack.enter_context(closing(PgFixture(dsn,schema)))
        else:
            from e2b_operation_provider import E2BOperationProvider
            provider=E2BOperationProvider(os.environ["AGENT_SANDBOX_ID"],os.environ["AGENT_PROBE_NAMESPACE"])
            provider.check()
        worker=uuid.uuid4().hex
        try:
            while True:
                if not drive(store,model,provider,worker): time.sleep(.15)
        except KeyboardInterrupt: pass

if __name__=="__main__": main()

