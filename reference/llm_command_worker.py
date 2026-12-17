"""Use the same durable execution step with the immutable LLM contract."""
from execution_worker import step as execution_step
from llm_command_model import LLMCommandModel,validate_endpoint
from workspace_tools import tool_definitions


def validate_model(store,model):
    p=store.profile
    if (not isinstance(model,LLMCommandModel) or model.url!=validate_endpoint(p.base_url)
        or model.model!=p.model or model.tools!=tool_definitions(store.registry)
        or model.max_completion_tokens!=p.max_completion_tokens or model.max_context_bytes!=p.max_context_bytes):
        raise ValueError("LLM model profile mismatch")


def step(store,model,provider,worker,ttl=90):
    return execution_step(store,model,provider,worker,ttl,model_validator=validate_model)
