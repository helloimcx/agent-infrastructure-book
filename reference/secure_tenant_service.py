"""Scoped DB logins for the original tenant runtime, without global directory access."""
import json
import os
from contextlib import closing
from agent_server import make_server
from llm_command_project import submit_project
from tenant_contract import Grants
from tenant_command_store import TenantCommandStore,ScopedTenantStore
from tenant_command_service import main
from secure_cell_db import initialize_secure,load_secure_cell,scoped_dsn


def initialize(dsn,cell,profile,bindings):
    if os.getenv("AGENT_SECURITY_BOOTSTRAP")!="1":raise ValueError("explicit dedicated DB bootstrap required")
    initialize_secure(dsn,cell,profile,bindings,os.environ["AGENT_RUNTIME_DB_PASSWORD"],os.environ["AGENT_ARTIFACT_DB_PASSWORD"])


def gateway(dsn,bind,port):
    grants=Grants(json.loads(os.environ["AGENT_TENANT_GRANTS"]))
    passwords=json.loads(os.environ["AGENT_RUNTIME_DB_PASSWORDS"])
    tenants={p.tenant for _,p in grants.entries}
    if set(passwords)!=tenants or len(set(passwords.values()))!=len(tenants):raise ValueError("distinct cell runtime credentials required")
    cells={}
    for tenant in sorted(tenants):
        cell_dsn=scoped_dsn(dsn,tenant,"runtime",passwords[tenant])
        cell,_,profile=load_secure_cell(cell_dsn,tenant)
        with closing(TenantCommandStore(cell_dsn,cell,profile)):pass
        cells[tenant]=(cell_dsn,cell,profile)
    def factory(principal):
        cs,cell,profile=cells[principal.tenant]
        return ScopedTenantStore(TenantCommandStore(cs,cell,profile),principal)
    with make_server(dsn,None,port,bind_host=bind,submit_handler=submit_project,max_run_body=262144,
                     authenticate=grants.authenticate,scoped_store_factory=factory) as server:server.serve_forever()


if __name__=="__main__":main(load=load_secure_cell,initialize=initialize,serve_gateway=gateway)
