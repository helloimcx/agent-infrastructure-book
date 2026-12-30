"""Safe POSIX control experiment: cwd, env, and descriptor limits.

The only files read are generated fixtures and /dev/null; no host secrets,
real tenant data, network, containers, namespace changes or privileged actions.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

CHILD = """
import errno, json, os, resource, sys
from pathlib import Path

result = {
    "workspace_file_visible": Path("input.txt").read_text() == "synthetic input",
    "sibling_fixture_visible": Path("../neighbor.txt").read_text() == "synthetic neighbor",
    "synthetic_env_visible": os.environ.get("MINIAGENT_EXAMPLE") == "demo-only",
}
if sys.argv[1] == "limited":
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    limit = 32 if hard == resource.RLIM_INFINITY else min(32, hard)
    resource.setrlimit(resource.RLIMIT_NOFILE, (limit, limit))
    descriptors = []
    reached = False
    try:
        for _ in range(64):
            try:
                descriptors.append(os.open(os.devnull, os.O_RDONLY))
            except OSError as exc:
                if exc.errno != errno.EMFILE:
                    raise
                reached = True
                break
        result.update(descriptor_limit_reached=reached, opened=len(descriptors), limit=limit)
    finally:
        for fd in descriptors:
            os.close(fd)
print(json.dumps(result))
"""


def run_demo():
    if os.name != "posix":
        raise RuntimeError("this probe requires POSIX descriptor limits")
    with tempfile.TemporaryDirectory(prefix="miniagent-isolation-") as tmp:
        root = Path(tmp)
        workspace = root / "workspace"
        workspace.mkdir()
        (workspace / "input.txt").write_text("synthetic input")
        (root / "neighbor.txt").write_text("synthetic neighbor")

        def probe(mode, env):
            completed = subprocess.run(
                [sys.executable, "-I", "-c", CHILD, mode],
                cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                capture_output=True, check=True, text=True, timeout=5)
            return json.loads(completed.stdout)

        return {
            "explicit_env": probe("plain", {"MINIAGENT_EXAMPLE": "demo-only"}),
            "clean_env": probe("plain", {}),
            "limited": probe("limited", {}),
        }


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2))
