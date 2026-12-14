"""Deterministic teaching harness. No shell, network, or model credentials."""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class Call:
    name: str
    arguments: dict
    call_id: str = ""

@dataclass(frozen=True)
class Reply:
    text: str = ""
    calls: tuple[Call, ...] = ()
    stop: str = "complete"

class HarnessError(RuntimeError):
    pass

class Harness:
    def __init__(self, model: Callable, tools: dict, max_steps=8):
        if max_steps < 1:
            raise ValueError("positive step budget required")
        self.model = model
        self.tools = tools
        self.max_steps = max_steps
        self.events = []

    def emit(self, kind, **payload):
        self.events.append({"seq": len(self.events) + 1, "kind": kind, **payload})

    def run(self, goal):
        self.events = []
        messages = [{"role": "user", "text": goal}]
        self.emit("run_started")
        for _ in range(self.max_steps):
            reply = self.model(tuple(messages))
            if not isinstance(reply, Reply) or reply.stop != "complete":
                self.emit("run_failed", reason="incomplete_model_reply")
                raise HarnessError("incomplete model reply")
            self.emit("model_completed", text=reply.text)
            messages.append({"role": "assistant", "reply": reply})
            if not reply.calls:
                self.emit("run_completed", text=reply.text)
                return reply.text
            # Validate the entire batch before issuing any effect.
            for call in reply.calls:
                tool = self.tools.get(call.name)
                if tool is None or not tool[0](call.arguments):
                    self.emit("run_failed", reason="invalid_tool")
                    raise HarnessError("unknown tool or invalid arguments")
            for call in reply.calls:
                self.emit("tool_requested", name=call.name)
                try:
                    result = self.tools[call.name][1](call.arguments)
                except Exception as exc:
                    self.emit("run_failed", reason="tool_error")
                    raise HarnessError("tool failed") from exc
                self.emit("tool_completed", name=call.name, result=result)
                messages.append({"role": "tool", "name": call.name, "result": result, "call_id": call.call_id})
        self.emit("run_failed", reason="step_budget")
        raise HarnessError("step budget exhausted")
