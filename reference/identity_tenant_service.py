"""Fourth opt-in overlay, keeping the upstream credential outside Worker."""
import os
from lifecycle_tenant_service import initialize as initialize_lifecycle,gateway
from identity_db import initialize_identity
from tenant_command_service import main
from secure_cell_db import load_secure_cell
from model_proxy_client import BrokerModel


def initialize(dsn,cell,profile,bindings):
    names=("AGENT_RUNTIME_DB_PASSWORD","AGENT_ARTIFACT_DB_PASSWORD","AGENT_GC_DB_PASSWORD",
           "AGENT_MODEL_DB_PASSWORD","AGENT_IDENTITY_DB_PASSWORD")
    values=[os.environ[n] for n in names]
    if len(set(values))!=len(values):raise ValueError("distinct service DB credentials required")
    initialize_lifecycle(dsn,cell,profile,bindings)
    initialize_identity(dsn,cell,*values[-2:])


def model_factory(profile,tools):
    if os.getenv("AGENT_MODEL_API_KEY"):raise ValueError("provider key forbidden in proxy Worker")
    return BrokerModel(profile,tools,os.environ["AGENT_MODEL_BROKER_URL"],os.environ["AGENT_WORKLOAD_BOOTSTRAP"])


if __name__=="__main__":
    main(load=load_secure_cell,initialize=initialize,serve_gateway=gateway,model_factory=model_factory)
