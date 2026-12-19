"""Metrics schema: fixed names and finite label domains, never Run IDs."""
DIMENSIONS=(
    ("agent_runs","runs","state",("queued","waiting_approval","running","cancel_requested","waiting_remote","needs_reconciliation","succeeded","failed","canceled")),
    ("agent_model_usage","usage_ledger","state",("pending","known","unknown")),
    ("agent_model_capabilities","model_capabilities","state",("issued","consumed","returned","unusable")),
    ("agent_operations","harness_operations","state",("planned","dispatching","running","completed","canceled","unknown")),
    ("agent_sandbox_resources","sandbox_resources","state",("provisioning","ready","draining","destroyed")),
    ("agent_sandbox_nodes","sandbox_nodes","health",("unknown","healthy","unavailable","quarantined")),
)
KINDS=("model_uncertain","command_uncertain","other_parked")
STATUSES=("open","approved")

def render(groups,cases,scalars):
    lines=[]
    for metric,_,label,values in DIMENSIONS:
        lines.append("# TYPE "+metric+" gauge")
        for value in values:
            lines.append(f'{metric}{{{label}="{value}"}} {groups[metric].get(value,0)}')
    lines.append("# TYPE agent_reconciliation_cases gauge")
    for kind in KINDS:
        for status in STATUSES:
            lines.append(f'agent_reconciliation_cases{{kind="{kind}",status="{status}"}} {cases.get((kind,status),0)}')
    for metric in ("agent_reported_model_tokens","agent_usage_unapplied","agent_oldest_parked_age_seconds"):
        lines.extend(("# TYPE "+metric+" gauge",f"{metric} {scalars[metric]}"))
    return "\n".join(lines)+"\n"
