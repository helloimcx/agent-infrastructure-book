"""Runtime/Control roles communicate with the Sandbox service only by RPC."""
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
from managed_project import ManagedProvider
from remote_managed_project import RemoteManagedProfile,RemoteProjectStore,initialize_remote
from remote_sandbox import RemoteDriver
from project_worker import step,ProjectScriptedModel


def read_profile(dsn,schema):
    with closing(open_db(dsn,schema)) as db:
        return RemoteManagedProfile(**json.loads(db.execute("SELECT config FROM unified_profile WHERE id=1").fetchone()[0]))


def main():
    p=argparse.ArgumentParser();p.add_argument("--role",required=True,choices=("init","api","worker","control"));p.add_argument("--allow-insecure-http",action="store_true");p.add_argument("--confirm-live",action="store_true");a=p.parse_args()
    dsn=os.environ["AGENT_PG_DSN"];schema=os.getenv("AGENT_REMOTE_SCHEMA","agent_remote_managed")
    with ExitStack() as stack:
        if a.role=="api":
            profile=read_profile(dsn,schema)
            with make_server(dsn,os.environ["AGENT_DEMO_TOKEN"],8765,store_factory=lambda _:RemoteProjectStore(dsn,profile,schema),bind_host="0.0.0.0") as server: server.serve_forever()
            return
        expected=None if a.role=="init" else read_profile(dsn,schema).provider_ref.split(":")[1]
        driver=RemoteDriver(os.environ["AGENT_PROVIDER_URL"],os.environ["AGENT_PROVIDER_TOKEN"],"worker" if a.role=="worker" else "control",expected,allow_http=a.allow_insecure_http)
        profile=RemoteManagedProfile(provider_ref="managed-project:"+driver.identity)
        if a.role=="init":
            initialize_remote(dsn,profile,int(os.getenv("AGENT_MANAGED_CAPACITY","2")),schema);return
        control=stack.enter_context(closing(ControlStore(dsn,schema,driver.identity)));worker=uuid.uuid4().hex
        if a.role=="control":
            while True:
                if not reconcile_one(control,driver,worker): time.sleep(.1)
        store=stack.enter_context(closing(RemoteProjectStore(dsn,profile,schema)))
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
