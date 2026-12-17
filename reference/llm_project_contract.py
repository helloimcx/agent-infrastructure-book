"""Import user-owned bounded projects and gate delivery on a current receipt."""
from command_contract import manifest, validate_command
from project_manifest import REPORT, manifest_entries
from workspace_tools import MAX_CONTENT_BYTES, content_digest, digest, path_arg, valid_text


def overlaps(a,b):
    return a==b or a.startswith(b+"/") or b.startswith(a+"/")


def editable_path(path):
    return path.endswith(".py") and not path.startswith("tests/") and not overlaps(path,REPORT)


def sources(files):
    return [f for f in files if f["path"]!=REPORT]


def tests_digest(files):
    return digest([e for e in manifest_entries(files) if e["path"].startswith("tests/")])


def import_project(project):
    if not isinstance(project,dict) or set(project)!={"files"} or not isinstance(project["files"],list) or not 1<=len(project["files"])<=15:
        raise ValueError("bounded project files required")
    files=[]
    for f in project["files"]:
        if not isinstance(f,dict) or set(f)!={"path","content"}:raise ValueError("invalid file")
        path=path_arg(f["path"]);content=f["content"]
        if overlaps(path,REPORT) or not valid_text(content,MAX_CONTENT_BYTES):raise ValueError("reserved path or invalid content")
        files.append({"path":path,"version":1,"content":content,"sha256":content_digest(content)})
    return manifest(sorted(files,key=lambda f:f["path"]),"python-unittest")


def build_delivery(files,snapshot,receipt,operation_id,result,initial_manifest_id,initial_tests_digest):
    validate_command(snapshot)
    current=sources(files)
    before=sources(snapshot["files"])
    if (snapshot["command"]!="python-unittest" or receipt.state!="completed" or receipt.exit_code!=0
        or receipt.oom or not receipt.container_id or manifest_entries(current)!=manifest_entries(before)
        or tests_digest(current)!=initial_tests_digest):
        raise ValueError("no current passing unittest receipt")
    manifest_entries(files)
    report=next((f for f in files if f["path"]==REPORT),None)
    old=next((f for f in snapshot["files"] if f["path"]==REPORT),None)
    imported=result.get("artifact_import",{})
    if (not report or report["version"]!=(old["version"]+1 if old else 1)
        or report["content"]!=receipt.report(snapshot) or not imported.get("ok")
        or imported.get("version")!=report["version"] or imported.get("sha256")!=report["sha256"]
        or any(result.get(k)!=v for k,v in receipt.summary(snapshot).items())):
        raise ValueError("report or result mismatch")
    return {"initial_manifest_id":initial_manifest_id,"verified_manifest_id":snapshot["manifest_id"],
            "project_manifest_id":digest(manifest_entries(current)), "files":current,"report":report,
            "verification":{"operation_id":operation_id,"execution_id":receipt.execution_id,
                            "container_id":receipt.container_id,"exit_code":0,"command":"python-unittest"}}
