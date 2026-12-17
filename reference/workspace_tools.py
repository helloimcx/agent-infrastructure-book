"""Small allow-listed tool registry with strict, deterministic JSON contracts."""
import ast
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Callable

MAX_CONTENT_BYTES = 2048
MAX_FILES = 16
MAX_VERSION = 129
MAX_BATCH = 4


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def content_digest(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def valid_text(value, limit):
    return (isinstance(value, str) and len(value.encode("utf-8")) <= limit
            and all(ord(ch) >= 32 or ch in "\t\n\r" for ch in value))


def path_arg(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 160
        or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", segment)
               for segment in value.split("/"))):
        raise ValueError("invalid workspace path")
    return value


def version_arg(value, minimum=1):
    if type(value) is not int or not minimum <= value <= MAX_VERSION:
        raise ValueError("invalid workspace version")
    return value


def read_args(args):
    if not isinstance(args, dict) or set(args) not in ({"path"}, {"path", "version"}):
        raise ValueError("invalid read arguments")
    path_arg(args["path"])
    if "version" in args:
        version_arg(args["version"])


def write_args(args):
    if not isinstance(args, dict) or set(args) != {"path", "expected_version", "content"}:
        raise ValueError("invalid write arguments")
    path_arg(args["path"])
    version_arg(args["expected_version"], 0)
    if not valid_text(args["content"], MAX_CONTENT_BYTES):
        raise ValueError("invalid file content")


def check_args(args):
    if not isinstance(args, dict) or set(args) != {"path", "expected_version"}:
        raise ValueError("invalid check arguments")
    if not path_arg(args["path"]).endswith(".py"):
        raise ValueError("Python source path required")
    version_arg(args["expected_version"])


def read_tool(context, args):
    row = context.read(args["path"], args.get("version"))
    if row is None:
        return {"ok": False, "error": "not_found", "path": args["path"]}
    return {"ok": True, "path": args["path"], **row}


def write_tool(context, args):
    return context.write(args["path"], args["expected_version"], args["content"])


def check_tool(context, args):
    row = context.read(args["path"])
    if row is None or row["version"] != args["expected_version"]:
        return {"ok": False, "error": "version_conflict", "path": args["path"],
                "current_version": row["version"] if row else 0}
    result = {"path": args["path"], "version": row["version"], "sha256": row["sha256"]}
    try:
        ast.parse(row["content"], filename=args["path"], mode="exec")
    except (SyntaxError, ValueError, RecursionError) as e:
        return {"ok": False, "error": "syntax_invalid", "line": getattr(e, "lineno", None), **result}
    return {"ok": True, "check": "python_syntax_only", **result}


@dataclass(frozen=True)
class ToolSpec:
    description: str
    properties: dict
    required: tuple
    validate: Callable
    execute: Callable


PATH = {"type": "string", "maxLength": 160, "description": "Relative logical workspace path, no traversal"}
VERSION = {"type": "integer", "minimum": 1, "maximum": MAX_VERSION}
EXPECTED = {"type": "integer", "minimum": 0, "maximum": MAX_VERSION}
REGISTRY = {
    "workspace_read": ToolSpec("Read a bounded text file at its current or specified immutable version.",
        {"path": PATH, "version": VERSION}, ("path",), read_args, read_tool),
    "workspace_write": ToolSpec("Write a text revision using expected_version (0 creates a new file).",
        {"path": PATH, "expected_version": EXPECTED, "content": {"type": "string", "maxLength": MAX_CONTENT_BYTES}},
        ("path", "expected_version", "content"), write_args, write_tool),
    "workspace_check_python": ToolSpec("Parse current Python source at the expected version; syntax only, no execution.",
        {"path": PATH, "expected_version": VERSION}, ("path", "expected_version"), check_args, check_tool),
}


def tool_definitions(registry=REGISTRY):
    return [{"type": "function", "function": {"name": name, "description": spec.description,
        "parameters": {"type": "object", "properties": spec.properties, "required": list(spec.required),
                       "additionalProperties": False}}} for name, spec in registry.items()]


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def normalize_call(call,registry=REGISTRY):
    if not isinstance(call, dict) or call.get("type") != "function":
        raise ValueError("invalid tool call")
    cid, fn = call.get("id"), call.get("function")
    if not valid_text(cid, 256) or not cid or not isinstance(fn, dict):
        raise ValueError("invalid call ID or function")
    name, raw = fn.get("name"), fn.get("arguments")
    if not isinstance(name, str) or name not in registry or not isinstance(raw, str) or len(raw.encode("utf-8")) > 16384:
        raise ValueError("unknown tool or invalid argument envelope")
    args = json.loads(raw, object_pairs_hook=_unique_pairs)
    registry[name].validate(args)
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": canonical(args)}}


def binding(call,registry=REGISTRY):
    fn = normalize_call(call,registry)["function"]
    args = json.loads(fn["arguments"])
    return fn["name"], args, digest({"tool": fn["name"], "arguments": args})


def dispatch(name, args, context, registry=REGISTRY):
    spec = registry[name]
    spec.validate(args)
    return spec.execute(context, args)

