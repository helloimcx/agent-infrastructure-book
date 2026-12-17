"""Explicit allow-listed, all-or-nothing snapshot update; no recursive diff scan."""
from project_manifest import REPORT, make_manifest, validate_manifest, validate_result
from workspace_tools import MAX_VERSION, content_digest


def apply_diff(base, current, changes, allowed_paths):
    """Return a new snapshot, without mutating either input; caller commits CAS.

    Updates and creations only. Every touched path has an expected version and
    content hash, and the entire base manifest must match current. No deletions.
    """
    validate_manifest(base); validate_manifest(current)
    if base["manifest_id"] != current["manifest_id"]:
        raise ValueError("stale input manifest")
    if not isinstance(changes, list) or not 1 <= len(changes) <= 16:
        raise ValueError("invalid change count")
    files = {entry["path"]: entry.copy() for entry in current["files"]}
    seen = set()
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"path", "expected_version", "expected_sha256", "content", "sha256"}:
            raise ValueError("invalid change envelope")
        path = change["path"]
        if not isinstance(path,str) or path not in allowed_paths or path in seen:
            raise ValueError("unauthorized or duplicate path")
        seen.add(path)
        old = files.get(path)
        version = old["version"] if old else 0
        sha = old["sha256"] if old else None
        if (type(change["expected_version"]) is not int or change["expected_version"] != version
                or change["expected_sha256"] != sha or version >= MAX_VERSION):
            raise ValueError("stale file version")
        if not isinstance(change["content"], str) or content_digest(change["content"]) != change["sha256"]:
            raise ValueError("change digest mismatch")
        files[path] = {"path":path, "version":version+1, "sha256":change["sha256"], "content":change["content"]}
    result = make_manifest(sorted(files.values(), key=lambda f:f["path"]))
    validate_manifest(result)
    return result


def import_report(base, current, result):
    validated = validate_result(base, result)
    artifact = validated["artifact"]
    if artifact is None:
        raise ValueError("no eligible artifact")
    old = next((entry for entry in base["files"] if entry["path"] == REPORT), None)
    change = {**artifact, "expected_version":old["version"] if old else 0,
              "expected_sha256":old["sha256"] if old else None}
    return apply_diff(base, current, [change], {REPORT})
