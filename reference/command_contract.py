"""Bounded, versioned project command contract; no shell, image or environment input."""
from project_manifest import manifest_entries
from workspace_tools import digest
from remote_sandbox import validate_request, id_arg, OID, MAX_EPOCH

COMMANDS=("python-check","python-unittest")
MAX_LOG=8192
MAX_COMMANDS=8
MAX_TIMEOUT=30


def manifest(files,command,timeout=10):
    p={"contract":"project-command-v1","command":command,"timeout":timeout,"manifest_id":digest(manifest_entries(files)),"files":files}
    validate_command(p);return p


def validate_command(p):
    if not isinstance(p,dict) or set(p)!={"contract","command","timeout","manifest_id","files"} or p["contract"]!="project-command-v1" or p["command"] not in COMMANDS or type(p["timeout"]) is not int or not 1<=p["timeout"]<=MAX_TIMEOUT:
        raise ValueError("invalid command contract")
    entries=manifest_entries(p["files"])
    if p["manifest_id"]!=digest(entries): raise ValueError("manifest digest mismatch")
    if not any(e["path"].endswith(".py") for e in entries): raise ValueError("Python project required")
    if p["command"]=="python-unittest" and not any(e["path"].startswith("tests/test_") and e["path"].endswith(".py") for e in entries): raise ValueError("tests/test_*.py required")
    return entries


def validate_command_request(req,role,provider_id):
    # Reuse v1 authentication, identity, role and fencing checks. For operations
    # validate the distinct command payload separately, not as the old suite.
    if not isinstance(req,dict): raise ValueError("invalid RPC")
    method=req.get("method")
    if method=="capabilities":
        if req.get("provider_id")!=provider_id:raise ValueError("provider identity mismatch")
        return validate_request(dict(req,method="identity"),role,provider_id)
    if method not in ("submit","cancel"):
        return validate_request(req,role,provider_id)
    a=req.get("args")
    if not isinstance(a,dict) or set(a)!={"resource_id","run_id","identity","epoch","operation_id","digest","payload"}: raise ValueError("invalid command request")
    lookup=dict(req,method="lookup",args={k:v for k,v in a.items() if k not in ("digest","payload")})
    validate_request(lookup,role,provider_id)
    validate_command(a["payload"])
    if digest(a["payload"])!=a["digest"]: raise ValueError("command digest mismatch")
