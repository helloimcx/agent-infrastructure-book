"""Cluster API / workers / control / pull-health monitor / node inventory status."""
import argparse
import json
import os
import time
import uuid
from contextlib import closing,ExitStack

from agent_server import make_server
from pg_store import open_db
from remote_sandbox import id_arg
from cluster_nodes import specs,discover,validate_tokens,NodeSpec,NodeRouter
from cluster_control import ClusterControl,probe_one
from cluster_project import ClusterProfile,ClusterProjectStore,initialize_cluster
from managed_project import ManagedProvider
from managed_control import reconcile_one
from manifest_cas import ManifestCAS
from project_worker import step,ProjectScriptedModel


def read_profile(dsn,schema):
    with closing(open_db(dsn,schema)) as db:
        return ClusterProfile(**json.loads(db.execute("SELECT config FROM unified_profile WHERE id=1").fetchone()[0]))


def main():
    p=argparse.ArgumentParser();p.add_argument("--role",required=True,choices=("init","api","worker","control","monitor","status"));p.add_argument("--allow-insecure-http",action="store_true");p.add_argument("--confirm-live",action="store_true");a=p.parse_args()
    dsn=os.environ["AGENT_PG_DSN"];schema=os.getenv("AGENT_CLUSTER_SCHEMA","agent_cluster")
    with ExitStack() as stack:
        if a.role=="api":
            profile=read_profile(dsn,schema)
            with make_server(dsn,os.environ["AGENT_DEMO_TOKEN"],8765,store_factory=lambda _:ClusterProjectStore(dsn,profile,schema),bind_host="0.0.0.0") as server: server.serve_forever()
            return
        if a.role=="status":
            profile=read_profile(dsn,schema)
            with closing(ClusterControl(dsn,schema,profile.provider_ref.split(":")[1])) as control: print(json.dumps(control.nodes(),indent=2))
            return
        nodes=specs(json.loads(os.environ["AGENT_CLUSTER_NODES"]),a.allow_insecure_http)
        tokens=validate_tokens(nodes,json.loads(os.environ["AGENT_CLUSTER_TOKENS"]))
        cluster_id=id_arg(os.environ["AGENT_CLUSTER_ID"])
        profile=ClusterProfile(provider_ref="managed-project:"+cluster_id)
        if a.role=="init":
            initialize_cluster(dsn,profile,discover(nodes,tokens,a.allow_insecure_http),schema);return
        if read_profile(dsn,schema)!=profile: raise ValueError("cluster profile mismatch")
        control=stack.enter_context(closing(ClusterControl(dsn,schema,cluster_id)))
        if [NodeSpec(b.node_id,b.url,b.capacity) for b in control.bindings]!=nodes: raise ValueError("configured inventory differs from registered bindings")
        worker=uuid.uuid4().hex
        if a.role=="monitor":
            while True:
                if not probe_one(control,tokens,worker,a.allow_insecure_http): time.sleep(.1)
        driver=NodeRouter(cluster_id,control.bindings,tokens,"control" if a.role=="control" else "worker",control.route,a.allow_insecure_http)
        if a.role=="control":
            while True:
                if not reconcile_one(control,driver,worker): time.sleep(.1)
        store=stack.enter_context(closing(ClusterProjectStore(dsn,profile,schema)))
        mode=os.getenv("AGENT_MANAGED_CAS_MODE","local")
        if mode=="local": cas=ManifestCAS(os.getenv("AGENT_MANAGED_CAS","/cas"))
        elif mode=="s3" and a.confirm_live:
            import boto3
            from s3_manifest_cas import S3ManifestCAS
            cas=S3ManifestCAS(boto3.client("s3",endpoint_url=os.getenv("AGENT_S3_ENDPOINT")),os.environ["AGENT_S3_BUCKET"])
        else: p.error("S3 mode requires --confirm-live and optional boto3 dependency")
        provider=ManagedProvider(control,driver,cas);model=ProjectScriptedModel()
        while True:
            if not step(store,model,provider,worker): time.sleep(.1)


if __name__=="__main__": main()
