"""API / Runtime / Control / Monitor for the immutable command cluster profile."""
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
from command_cluster_project import CommandClusterProfile,CommandClusterStore,initialize_command_cluster
from command_cluster_worker import CommandScriptedModel,step
from command_cas import CommandCAS
from managed_project import ManagedProvider
from managed_control import reconcile_one


def read_profile(dsn,schema):
    with closing(open_db(dsn,schema)) as db:
        return CommandClusterProfile(**json.loads(db.execute("SELECT config FROM unified_profile WHERE id=1").fetchone()[0]))


def main():
    p=argparse.ArgumentParser();p.add_argument("--role",required=True,choices=("init","api","worker","control","monitor","status"))
    p.add_argument("--allow-insecure-http",action="store_true");p.add_argument("--bind",default="127.0.0.1")
    a=p.parse_args()
    dsn=os.environ["AGENT_PG_DSN"];schema=os.getenv("AGENT_COMMAND_CLUSTER_SCHEMA","agent_command_cluster")
    with ExitStack() as stack:
        if a.role=="api":
            profile=read_profile(dsn,schema)
            with make_server(dsn,os.environ["AGENT_DEMO_TOKEN"],8765,store_factory=lambda _:CommandClusterStore(dsn,profile,schema),bind_host=a.bind) as server:server.serve_forever()
            return
        if a.role=="status":
            profile=read_profile(dsn,schema)
            with closing(ClusterControl(dsn,schema,profile.provider_ref.split(":")[1])) as control:print(json.dumps(control.nodes(),indent=2))
            return
        nodes=specs(json.loads(os.environ["AGENT_CLUSTER_NODES"]),a.allow_insecure_http)
        tokens=validate_tokens(nodes,json.loads(os.environ["AGENT_CLUSTER_TOKENS"]))
        cluster_id=id_arg(os.environ["AGENT_CLUSTER_ID"]);image_id=os.environ["AGENT_COMMAND_IMAGE_ID"]
        profile=CommandClusterProfile(provider_ref="managed-project:"+cluster_id,image_id=image_id)
        if a.role=="init":
            initialize_command_cluster(dsn,profile,discover_commands(nodes,tokens,image_id,a.allow_insecure_http),schema);return
        if profile!=read_profile(dsn,schema):raise ValueError("profile mismatch")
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
        store=stack.enter_context(closing(CommandClusterStore(dsn,profile,schema)))
        provider=ManagedProvider(control,driver,CommandCAS(os.getenv("AGENT_MANAGED_CAS","/cas")));model=CommandScriptedModel()
        while True:
            if not step(store,model,provider,worker):time.sleep(.1)


if __name__=="__main__":main()
