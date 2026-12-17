"""Bounded multi-file, content-addressed manifest and deterministic report contract."""
import hashlib
import json
import re
from pathlib import Path

from workspace_tools import (MAX_CONTENT_BYTES, MAX_FILES, MAX_VERSION, canonical, content_digest,
                             digest, path_arg, version_arg, valid_text)

SUITE = "two-module-add-v1"
SOURCE_A = "src/calculator.py"
SOURCE_B = "src/adjustment.py"
REPORT = "reports/test-results.json"
MAX_LOG = 768
HEX = re.compile(r"[a-f0-9]{64}")


def manifest_entries(files):
    if not isinstance(files,list) or not 1<=len(files)<=MAX_FILES:
        raise ValueError("invalid file count")
    items=[]
    for file in files:
        if not isinstance(file,dict) or set(file)!={"path","version","sha256","content"}:
            raise ValueError("invalid file entry")
        path=path_arg(file["path"])
        version_arg(file["version"])
        if not valid_text(file["content"],MAX_CONTENT_BYTES) or file["sha256"]!=content_digest(file["content"]):
            raise ValueError("invalid file content or digest")
        items.append({"path":path,"version":file["version"],"sha256":file["sha256"]})
    paths=[item["path"] for item in items]
    if paths!=sorted(set(paths)):
        raise ValueError("paths must be unique and sorted")
    if any(other.startswith(path+"/") for path in paths for other in paths if path!=other):
        raise ValueError("file/directory collision")
    return items


def make_manifest(files):
    entries=manifest_entries(files)
    return {"suite":SUITE,"manifest_id":digest(entries),"files":files}


def validate_manifest(payload):
    if not isinstance(payload,dict) or set(payload)!={"suite","manifest_id","files"} or payload["suite"]!=SUITE:
        raise ValueError("invalid manifest envelope")
    entries=manifest_entries(payload["files"])
    if payload["manifest_id"]!=digest(entries):
        raise ValueError("manifest digest mismatch")
    if not {SOURCE_A,SOURCE_B}.issubset({item["path"] for item in entries}):
        raise ValueError("required project files missing")
    return entries


def materialize(payload,root):
    validate_manifest(payload)
    root=Path(root)
    if not root.is_dir() or root.is_symlink() or any(root.iterdir()):
        raise ValueError("fresh materialization directory required")
    for file in payload["files"]:
        path=root.joinpath(*file["path"].split("/"))
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("xb") as out:
            out.write(file["content"].encode("utf-8"))


def report_artifact(result):
    # Exactly one provider-owned artifact, independent of any model-chosen path.
    content=canonical({k:result[k] for k in ("manifest_id","suite","status","ok","exit_code","log")})+"\n"
    if not valid_text(content,MAX_CONTENT_BYTES):
        raise ValueError("report exceeds workspace bound")
    return {"path":REPORT,"sha256":content_digest(content),"content":content}


def make_result(payload,status,log="",exit_code=None):
    # Fixed suite emits ASCII. Replacement protects the bounded JSON artifact
    # even if a platform error contains unexpected non-ASCII/control chars.
    log="".join(c if c in "\n\t\r" or 32<=ord(c)<=126 else "?" for c in log)[:MAX_LOG]
    result={"manifest_id":payload["manifest_id"],"suite":SUITE,"status":status,
            "ok":status=="passed","exit_code":exit_code,"log":log,"artifact":None}
    if status in ("passed","failed"):
        result["artifact"]=report_artifact(result)
    return result


def validate_result(payload,result):
    if not isinstance(result,dict) or set(result)!={"manifest_id","suite","status","ok","exit_code","log","artifact"}:
        raise ValueError("invalid result")
    if result["manifest_id"]!=payload["manifest_id"] or result["suite"]!=SUITE:
        raise ValueError("result snapshot mismatch")
    status=result["status"]
    if status not in ("pending","running","unknown","canceled","passed","failed","rejected","timed_out","executor_error"):
        raise ValueError("invalid status")
    if type(result["ok"]) is not bool or result["ok"]!=(status=="passed") or not valid_text(result["log"],MAX_LOG):
        raise ValueError("invalid status/log")
    code=result["exit_code"]
    expected={"passed":0,"failed":1,"rejected":2}
    if status in expected:
        if type(code) is not int or code!=expected[status]:
            raise ValueError("wrong exit code")
    elif status!="executor_error" and code is not None:
        raise ValueError("unexpected exit code")
    elif code is not None and (type(code) is not int or not -255<=code<=255):
        raise ValueError("invalid exit code")
    expected_artifact=report_artifact(result) if status in ("passed","failed") else None
    if result["artifact"]!=expected_artifact:
        raise ValueError("invalid or altered artifact")
    return result
