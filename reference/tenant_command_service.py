"""Shared authenticated API; fixed per-cell Worker/Control/Monitor processes."""
import argparse
import json
import os
import time
import uuid
from contextlib import closing,ExitStack

from agent_server import make_server
from cluster_nodes import specs,NodeSpec,validate_tokens
from cluster_control import ClusterControl,probe_one
from command_cluster_nodes import discover_commands,CommandNodeRouter,probe_command
from llm_command_project import LLMCommandProfile,submit_project
from llm_command_service import read_profile
from llm_command_model import LLMCommandModel
from llm_command_worker import step
from command_cas import CommandCAS
from managed_project import ManagedProvider
from managed_control import reconcile_one
from tenant_contract import Cell,Grants,identifier
from tenant_directory import resolve_cell
from tenant_command_store import TenantCommandStore,ScopedTenantStore,initialize_tenant,verify_profile
from workspace_tools import tool_definitions


def load_cell(dsn,tenant):
    cell,bindings=resolve_cell(dsn,tenant)
    profile=read_profile(dsn,cell.schema)
    verify_profile(cell,profile)
    return cell,bindings,profile


def gateway(dsn,bind,port):
    grants=Grants(json.loads(os.environ["AGENT_TENANT_GRANTS"]))
    cells={}
    for _,principal in grants.entries:
        if principal.tenant not in cells:
            cell,_,profile=load_cell(dsn,principal.tenant)
            with closing(TenantCommandStore(dsn,cell,profile)):pass
            cells[principal.tenant]=(cell,profile)
    def factory(principal):
        cell,profile=cells[principal.tenant]
        return ScopedTenantStore(TenantCommandStore(dsn,cell,profile),principal)
    with make_server(dsn,None,port,bind_host=bind,submit_handler=submit_project,max_run_body=262144,
                     authenticate=grants.authenticate,scoped_store_factory=factory) as server:server.serve_forever()


def main(load=load_cell,initialize=initialize_tenant,serve_gateway=gateway,model_factory=None):
    p=argparse.ArgumentParser();p.add_argument("--role",required=True,choices=("init","gateway","worker","control","monitor","status"));p.add_argument("--allow-insecure-http",action="store_true");p.add_argument("--bind",default="127.0.0.1");p.add_argument("--port",type=int,default=8765)
    a=p.parse_args();dsn=os.environ["AGENT_PG_DSN"]
    if a.role=="gateway":serve_gateway(dsn,a.bind,a.port);return
    tenant=identifier(os.environ["AGENT_TENANT"])
    if a.role=="status":
        cell,_,_=load(dsn,tenant)
        with closing(ClusterControl(dsn,cell.schema,cell.cluster_id)) as control:print(json.dumps(control.nodes(),indent=2))
        return
    nodes=specs(json.loads(os.environ["AGENT_CLUSTER_NODES"]),a.allow_insecure_http)
    tokens=validate_tokens(nodes,json.loads(os.environ["AGENT_CLUSTER_TOKENS"]))
    if a.role=="init":
        profile=LLMCommandProfile(provider_ref="managed-project:"+os.environ["AGENT_CLUSTER_ID"],image_id=os.environ["AGENT_COMMAND_IMAGE_ID"],
            base_url=os.environ["AGENT_MODEL_BASE_URL"],model=os.environ["AGENT_MODEL_NAME"],
            max_calls=int(os.getenv("AGENT_MODEL_MAX_CALLS","12")),token_threshold=int(os.getenv("AGENT_MODEL_TOKEN_THRESHOLD","20000")),
            max_completion_tokens=int(os.getenv("AGENT_MODEL_MAX_COMPLETION_TOKENS","1024")),max_context_bytes=int(os.getenv("AGENT_MODEL_MAX_CONTEXT_BYTES","131072")))
        cell=Cell(tenant,os.environ["AGENT_CLUSTER_ID"],profile.version,int(os.environ["AGENT_TENANT_MAX_OUTSTANDING"]),int(os.environ["AGENT_TENANT_MAX_MODEL_REQUESTS"]))
        initialize(dsn,cell,profile,discover_commands(nodes,tokens,profile.image_id,a.allow_insecure_http));return
    cell,bindings,profile=load(dsn,tenant)
    if (cell.cluster_id,profile.image_id)!=(os.environ["AGENT_CLUSTER_ID"],os.environ["AGENT_COMMAND_IMAGE_ID"]) or [NodeSpec(b.node_id,b.url,b.capacity) for b in bindings]!=nodes:raise ValueError("cell inventory mismatch")
    with ExitStack() as stack:
        control=stack.enter_context(closing(ClusterControl(dsn,cell.schema,cell.cluster_id)))
        if control.bindings!=bindings:raise ValueError("directory/provider mismatch")
        worker=uuid.uuid4().hex
        if a.role=="monitor":
            while True:
                if not probe_one(control,tokens,worker,a.allow_insecure_http,probe_fn=lambda b,t,h:probe_command(b,t,h,profile.image_id)):time.sleep(.1)
        driver=CommandNodeRouter(cell.cluster_id,bindings,tokens,"control" if a.role=="control" else "worker",control.route,profile.image_id,a.allow_insecure_http)
        if a.role=="control":
            while True:
                if not reconcile_one(control,driver,worker):time.sleep(.1)
        store=stack.enter_context(closing(TenantCommandStore(dsn,cell,profile)))
        provider=ManagedProvider(control,driver,CommandCAS(os.environ["AGENT_MANAGED_CAS"]))
        if model_factory is not None:
            model=model_factory(profile,tool_definitions(store.registry))
        else:
            if profile.base_url.startswith("https:") and os.getenv("AGENT_CONFIRM_LIVE")!="1":raise ValueError("explicit live confirmation required")
            model=LLMCommandModel(profile.base_url,os.environ["AGENT_MODEL_API_KEY"],profile.model,tool_definitions(store.registry),profile.max_completion_tokens,profile.max_context_bytes)
        while True:
            if not step(store,model,provider,worker):time.sleep(.1)


if __name__=="__main__":main()
