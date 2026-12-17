"""Separate API, Agent Worker, Provisioner/Reconciler and isolated runner roles."""
import argparse
import json
import os
import time
import uuid
from contextlib import closing,ExitStack

from agent_server import make_server
from pg_store import open_db
from manifest_cas import ManifestCAS
from managed_control import ControlStore,reconcile_one
from managed_driver import DriverRegistry
from managed_project import ManagedProfile,ManagedProjectStore,ManagedProvider,initialize_managed
from project_worker import step,ProjectScriptedModel


def main():
    p=argparse.ArgumentParser();p.add_argument("--role",required=True,choices=("init","api","worker","control"));p.add_argument("--confirm-live",action="store_true");a=p.parse_args()
    dsn=os.environ["AGENT_PG_DSN"];schema=os.getenv("AGENT_MANAGED_SCHEMA","agent_managed")
    with ExitStack() as stack:
        if a.role=="api":
            with closing(open_db(dsn,schema)) as db:
                profile=ManagedProfile(**json.loads(db.execute("SELECT config FROM unified_profile WHERE id=1").fetchone()[0]))
            with make_server(dsn,os.environ["AGENT_DEMO_TOKEN"],8765,store_factory=lambda _:ManagedProjectStore(dsn,profile,schema),bind_host="0.0.0.0") as server:
                server.serve_forever()
            return
        driver=stack.enter_context(closing(DriverRegistry(os.getenv("AGENT_MANAGED_SPOOL","/spool"))))
        profile=ManagedProfile(provider_ref="managed-project:"+driver.identity)
        if a.role=="init":
            initialize_managed(dsn,profile,int(os.getenv("AGENT_MANAGED_CAPACITY","2")),schema);return
        control=stack.enter_context(closing(ControlStore(dsn,schema,driver.identity)))
        worker=uuid.uuid4().hex
        if a.role=="control":
            while True:
                if not reconcile_one(control,driver,worker): time.sleep(.1)
        store=stack.enter_context(closing(ManagedProjectStore(dsn,profile,schema)))
        mode=os.getenv("AGENT_MANAGED_CAS_MODE","local")
        if mode=="local": cas=ManifestCAS(os.getenv("AGENT_MANAGED_CAS","/cas"))
        elif mode=="s3" and a.confirm_live:
            import boto3
            from s3_manifest_cas import S3ManifestCAS
            cas=S3ManifestCAS(boto3.client("s3",endpoint_url=os.getenv("AGENT_S3_ENDPOINT")),os.environ["AGENT_S3_BUCKET"])
        else: p.error("S3 mode requires --confirm-live and optional boto3 dependency")
        provider=ManagedProvider(control,driver,cas)
        model=ProjectScriptedModel()
        while True:
            if not step(store,model,provider,worker): time.sleep(.1)


if __name__=="__main__": main()
