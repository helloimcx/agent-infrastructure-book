"""Fifth independent overlay; initialize the narrowly scoped ops principals."""
import os
from identity_tenant_service import initialize as initialize_identity,gateway,model_factory
from observability_db import initialize_observability
from tenant_command_service import main
from secure_cell_db import load_secure_cell


def initialize(dsn,cell,profile,bindings):
    names=("AGENT_RUNTIME_DB_PASSWORD","AGENT_ARTIFACT_DB_PASSWORD","AGENT_GC_DB_PASSWORD",
           "AGENT_MODEL_DB_PASSWORD","AGENT_IDENTITY_DB_PASSWORD","AGENT_OBSERVER_DB_PASSWORD",
           "AGENT_RECONCILER_DB_PASSWORD","AGENT_RECOVERY_DB_PASSWORD")
    values=[os.environ[n] for n in names]
    if len(set(values))!=len(values):raise ValueError("distinct service DB credentials required")
    initialize_identity(dsn,cell,profile,bindings)
    initialize_observability(dsn,cell,*values[-3:])


if __name__=="__main__":
    main(load=load_secure_cell,initialize=initialize,serve_gateway=gateway,model_factory=model_factory)
