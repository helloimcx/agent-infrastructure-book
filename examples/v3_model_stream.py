"""Strict, bounded Chat-Completions-shaped *subset* over real SSE transport.

A whole validated reply is returned to Harness only after finish + [DONE].
One choice, full tool name and ID in first delta, up to eight calls. Reject
unsupported content rather than pretending to implement all provider features.
No provider retries, durable execution ledger, token authorization, or actual LLM.
"""
from dataclasses import dataclass, field
import json
from urllib.request import Request

from minimal_harness import Call, Reply, HarnessError
from model_adapter import ChatAdapter, TOOLS, MAX_RESPONSE


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def bad_constant(_):
    raise ValueError("non-finite JSON constant")


def decode(value):
    return json.loads(value, object_pairs_hook=unique_pairs, parse_constant=bad_constant)


def frames(stream, limit):
    """Only a single data line then blank line; handle CRLF, bound total bytes."""
    consumed = 0

    def line():
        nonlocal consumed
        raw = stream.readline(limit - consumed + 1)
        consumed += len(raw)
        if consumed > limit:
            raise ValueError("stream byte limit exceeded")
        if not raw or not raw.endswith(b"\n"):
            raise ValueError("incomplete stream frame")
        return raw.rstrip(b"\r\n")

    while True:
        data = line()
        if not data.startswith(b"data: ") or line() != b"":
            raise ValueError("unsupported SSE frame")
        body = data[6:].decode("utf-8")
        yield body
        if body == "[DONE]":
            return


@dataclass
class PendingCall:
    call_id: str
    name: str
    fragments: list = field(default_factory=list)


def read_reply(stream, on_usage=None, limit=MAX_RESPONSE):
    response_id = None
    finish = None
    usage_seen = False
    pending = {}
    text = []

    for body in frames(stream, limit):
        if body == "[DONE]":
            if finish is None or bool(pending) != (finish == "tool_calls"):
                raise ValueError("missing or inconsistent finish")
            calls = []
            ids = set()
            if sorted(pending) != list(range(len(pending))):
                raise ValueError("non-contiguous tool indices")
            for index in sorted(pending):
                p = pending[index]
                args = decode("".join(p.fragments))
                if p.call_id in ids or p.name != "analyze" or not isinstance(args, dict):
                    raise ValueError("invalid tool batch")
                ids.add(p.call_id)
                calls.append(Call(p.name, args, p.call_id))
            return Reply("".join(text), tuple(calls))

        value = decode(body)
        if not isinstance(value, dict):
            raise ValueError("expected object")
        rid = value.get("id")
        if not isinstance(rid, str) or not rid or response_id not in (None, rid):
            raise ValueError("response identity changed")
        response_id = rid
        choices = value.get("choices")
        if choices == []:
            usage = value.get("usage")
            if (finish is None or usage_seen or not isinstance(usage, dict)
                    or any(type(usage.get(k)) is not int or usage[k] < 0
                           for k in ("prompt_tokens", "completion_tokens", "total_tokens"))):
                raise ValueError("invalid usage frame")
            usage_seen = True
            if on_usage is not None:
                # Preserve confirmed usage independently from usable completion.
                on_usage(response_id, usage)
            continue
        if (finish is not None or not isinstance(choices, list) or len(choices) != 1
                or not isinstance(choices[0], dict)):
            raise ValueError("unexpected choice")
        choice = choices[0]
        if type(choice.get("index")) is not int or choice["index"] != 0:
            raise ValueError("only one choice supported")
        delta = choice.get("delta")
        if not isinstance(delta, dict) or set(delta) - {"role", "content", "tool_calls"}:
            raise ValueError("unsupported delta")
        if delta.get("role", "assistant") != "assistant":
            raise ValueError("unexpected role")
        content = delta.get("content")
        if content is not None:
            if not isinstance(content, str):
                raise ValueError("unsupported content")
            text.append(content)
        entries = delta.get("tool_calls", [])
        if not isinstance(entries, list):
            raise ValueError("invalid tool calls")
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) - {"index", "id", "type", "function"}:
                raise ValueError("unsupported tool delta")
            idx = entry.get("index")
            fun = entry.get("function")
            if (type(idx) is not int or not 0 <= idx < 8 or not isinstance(fun, dict)
                    or set(fun) - {"name", "arguments"}):
                raise ValueError("invalid tool index or function")
            if idx not in pending:
                call_id, name = entry.get("id"), fun.get("name")
                if (not isinstance(call_id, str) or not call_id or name != "analyze"
                        or entry.get("type") != "function"):
                    raise ValueError("missing/full tool identity required")
                pending[idx] = PendingCall(call_id, name)
            p = pending[idx]
            if (entry.get("id", p.call_id) != p.call_id
                    or fun.get("name", p.name) != p.name
                    or entry.get("type", "function") != "function"):
                raise ValueError("tool identity changed")
            fragment = fun.get("arguments", "")
            if not isinstance(fragment, str):
                raise ValueError("invalid argument fragment")
            p.fragments.append(fragment)
        reason = choice.get("finish_reason")
        if reason is not None:
            if reason not in ("stop", "tool_calls"):
                raise ValueError("incomplete response")
            finish = reason
    raise ValueError("missing terminal frame")


class StreamAdapter(ChatAdapter):
    def __call__(self, history, on_usage=None):
        payload = {"model": self.model, "messages": self.messages(history),
                   "tools": TOOLS, "stream": True,
                   "stream_options": {"include_usage": True}, "max_tokens": 512}
        req = Request(self.url, data=json.dumps(payload).encode(),
                      headers={"Authorization": "Bearer " + self.key,
                               "Content-Type": "application/json",
                               "Accept": "text/event-stream"})
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                if response.headers.get_content_type() != "text/event-stream":
                    raise ValueError("expected SSE")
                return read_reply(response, on_usage)
        except Exception:
            # Don't echo malformed provider payloads or credentials.
            raise HarnessError("incomplete or unsupported streamed model reply") from None
