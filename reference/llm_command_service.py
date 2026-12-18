"""API / Runtime / Control / Monitor for the immutable LLM command cluster profile."""
import argparse
import json
import os
import time
import uuid
from contextlib import closing,ExitStack

from agent_server import make_server
from pg_store import open_db
from remote_sandbox import id_arg
from cluster_nodes import specs,NodeSpec,validate_tokens
from cluster_control import ClusterControl,probe_one
from command_cluster_nodes import discover_commands,CommandNodeRouter,probe_command
from llm_command_project import LLMCommandProfile,LLMCommandStore,initialize_llm_cluster,submit_project
from llm_command_model import LLMCommandModel
from workspace_tools import tool_definitions
from llm_command_worker import step
from command_cas import CommandCAS
from managed_project import ManagedProvider
from managed_control import reconcile_one


def read_profile(dsn,schema):
    with closing(open_db(dsn,schema)) as db:
        return LLMCommandProfile(**json.loads(db.execute("SELECT config FROM unified_profile WHERE id=1").fetchone()[0]))


def main():
    p=argparse.ArgumentParser();p.add_argument("--role",required=True,choices=("init","api","worker","control","monitor","status"))
    p.add_argument("--allow-insecure-http",action="store_true");p.add_argument("--bind",default="127.0.0.1")
    a=p.parse_args()
    dsn=os.environ["AGENT_PG_DSN"];schema=os.getenv("AGENT_LLM_CLUSTER_SCHEMA","agent_llm_command_cluster")
    if schema.startswith("agent_tenant_"):raise ValueError("use tenant_command_service for tenant schemas")
    with ExitStack() as stack:
        if a.role=="api":
            profile=read_profile(dsn,schema)
            with make_server(dsn,os.environ["AGENT_DEMO_TOKEN"],8765,store_factory=lambda _:LLMCommandStore(dsn,profile,schema),bind_host=a.bind,submit_handler=submit_project,max_run_body=262144) as server:server.serve_forever()
            return
        if a.role=="status":
            profile=read_profile(dsn,schema)
            with closing(ClusterControl(dsn,schema,profile.provider_ref.split(":")[1])) as control:print(json.dumps(control.nodes(),indent=2))
            return
        nodes=specs(json.loads(os.environ["AGENT_CLUSTER_NODES"]),a.allow_insecure_http)
        tokens=validate_tokens(nodes,json.loads(os.environ["AGENT_CLUSTER_TOKENS"]))
        cluster_id=id_arg(os.environ["AGENT_CLUSTER_ID"]);image_id=os.environ["AGENT_COMMAND_IMAGE_ID"]
        if a.role=="init":
            profile=LLMCommandProfile(provider_ref="managed-project:"+cluster_id,image_id=image_id,
                base_url=os.environ["AGENT_MODEL_BASE_URL"],model=os.environ["AGENT_MODEL_NAME"],
                max_calls=int(os.getenv("AGENT_MODEL_MAX_CALLS","12")),token_threshold=int(os.getenv("AGENT_MODEL_TOKEN_THRESHOLD","20000")),
                max_completion_tokens=int(os.getenv("AGENT_MODEL_MAX_COMPLETION_TOKENS","1024")),
                max_context_bytes=int(os.getenv("AGENT_MODEL_MAX_CONTEXT_BYTES","131072")))
            initialize_llm_cluster(dsn,profile,discover_commands(nodes,tokens,image_id,a.allow_insecure_http),schema);return
        profile=read_profile(dsn,schema)
        if (profile.provider_ref,profile.image_id)!=("managed-project:"+cluster_id,image_id):raise ValueError("profile mismatch")
        control=stack.enter_context(closing(ClusterControl(dsn,schema,cluster_id)))
        if [NodeSpec(b.node_id,b.url,b.capacity) for b in control.bindings]!=nodes:raise ValueError("inventory mismatch")
        worker=uuid.uuid4().hex
        if a.role=="monitor":
            while True:
                if not probe_one(control,tokens,worker,a.allow_insecure_http,probe_fn=lambda b,t,h:probe_command(b,t,h,image_id)):time.sleep(.1)
        driver=CommandNodeRouter(cluster_id,control.bindings,tokens,"control" if a.role=="control" else "worker",control.route,image_id,a.allow_insecure_http)
        if a.role=="control":
            while True:
                if not reconcile_one(control,driver,worker):time.sleep(.1)
        store=stack.enter_context(closing(LLMCommandStore(dsn,profile,schema)))
        provider=ManagedProvider(control,driver,CommandCAS(os.getenv("AGENT_MANAGED_CAS","/cas")))
        if profile.base_url.startswith("https:") and os.getenv("AGENT_CONFIRM_LIVE")!="1":raise ValueError("explicit live model confirmation required")
        model=LLMCommandModel(profile.base_url,os.environ["AGENT_MODEL_API_KEY"],profile.model,tool_definitions(store.registry),profile.max_completion_tokens,profile.max_context_bytes)
        while True:
            if not step(store,model,provider,worker):time.sleep(.1)


if __name__=="__main__":main()
