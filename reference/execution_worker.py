"""Drive a real failing test → edit → passing test using the durable loop."""
import json
from persistent_runtime import LostLease
from unified_worker import ProtocolError
from workspace_worker import WorkspaceScriptedModel, validate_batch, _batch, _call, _answer
from workspace_store import SEED_PATH, SEED_CONTENT, FIXED_CONTENT
from execution_store import EXEC_REGISTRY, TEST_TOOL


class ExecutionScriptedModel(WorkspaceScriptedModel):
    def complete(self,phase,history,settle):
        settle(None,{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0})
        rounds=sum(msg["role"]=="assistant" for msg in history)
        results=[json.loads(msg["content"]) for msg in history if msg["role"]=="tool"]
        if rounds==0:
            return _batch(_call("read-seed","workspace_read",path=SEED_PATH))
        if rounds==1 and results[-1].get("ok") and results[-1].get("content")==SEED_CONTENT:
            return _batch(_call("test-before",TEST_TOOL,expected_version=results[-1]["version"]))
        if rounds==2 and results[-1].get("status")=="failed":
            return _batch(_call("write-fix","workspace_write",path=SEED_PATH,expected_version=results[-1]["version"],content=FIXED_CONTENT))
        if rounds==3 and results[-1].get("ok"):
            return _batch(_call("test-after",TEST_TOOL,expected_version=results[-1]["version"]))
        if rounds==4 and results[-1].get("status")=="passed" and results[-1]["sha256"]==results[-2]["sha256"]:
            return _answer("Demo repaired: version 1 failed the real calculator suite; version 2 passed all four cases.")
        return _answer("Demo could not verify the repair; inspect the recorded execution results.")


def step(store,model,journal,worker,ttl=90,after_submit=lambda:None,model_validator=None):
    if store.provider_binding(journal)!=store.profile.provider_ref:
        raise ValueError("executor journal identity mismatch")
    if model_validator is not None:
        model_validator(store,model)
    elif not isinstance(model,ExecutionScriptedModel):
        raise ValueError("scripted execution model required")
    lease=store.claim(worker,ttl)
    if lease is None:
        return False
    try:
        # A managed provider binds each claim to its Run and fencing epoch.
        if hasattr(journal,"for_lease"):
            journal=journal.for_lease(lease)
        state,phase,history=store.checkpoint(lease)
        if state=="running" and phase in ("first_model","final_model"):
            req=store.reserve(lease)
            if req is None:
                return True
            try:
                settle=lambda rid,usage:store.settle(req,rid,usage)
                if hasattr(model,"complete_reserved"):
                    reason,msg=model.complete_reserved(lease,req,phase,history,settle)
                else:
                    reason,msg=model.complete(phase,history,settle)
                message=validate_batch(reason,msg,history,store.registry)
                calls=message.get("tool_calls",[])
                if any(c["function"]["name"]==store.test_tool for c in calls) and len(calls)!=1:
                    raise ProtocolError("external test must be a standalone batch")
            except Exception:
                store.settle(req,None,None)
                store.park(lease,"model_response_unusable")
                return True
            store.settle(req,None,None)
            store.model_committed(lease,req,phase,history,message)
            return True
        op=store.prepare_next(lease,state)
        if op is None:
            return True
        oid,sha,payload,opstate=op
        try:
            if state=="cancel_requested":
                obs=journal.cancel(oid,sha,payload)
            elif opstate=="planned":
                obs=journal.submit(oid,sha,payload)
                after_submit()
            else:
                obs=journal.lookup(oid)
        except Exception as first_error:
            try: obs=journal.lookup(oid)
            except Exception as lookup_error:
                # Only stores with a durable, bounded transport recovery policy
                # may defer an ambiguous receipt. Defaults still park.
                if hasattr(store,"defer_provider_error") and store.defer_provider_error(lease,oid,first_error,lookup_error):
                    return True
                obs=None
        store.observe_execution(lease,oid,sha,payload,obs)
    except LostLease:
        pass
    return True

