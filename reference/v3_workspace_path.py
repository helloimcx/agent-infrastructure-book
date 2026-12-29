"""Teaching probe: a trusted, stable root in a private POSIX fixture.
Not a general filesystem sandbox; no untrusted directory renames/mounts.
"""
import json
import os
import stat
import tempfile
from contextlib import ExitStack
from pathlib import Path

from workspace_tools import path_arg


def read_small(root, path, limit=2048):
    parts = path_arg(path).split("/")
    if type(limit) is not int or not 0 <= limit <= 2048:
        raise ValueError("invalid read limit")
    with ExitStack() as stack:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root, flags)
        stack.callback(os.close, fd)
        for part in parts[:-1]:
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        stack.callback(os.close, leaf)
        if not stat.S_ISREG(os.fstat(leaf).st_mode):
            raise ValueError("regular file required")
        value = bytearray()
        while len(value) <= limit:
            chunk = os.read(leaf, limit + 1 - len(value))
            if not chunk:
                return bytes(value)
            value.extend(chunk)
        raise ValueError("file too large")


def demonstrate():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / "workspace"
        other = Path(directory) / "neighbor"
        (root / "src").mkdir(parents=True)
        other.mkdir()
        (other / "calculator.py").write_text("neighbor-fixture")
        (root / "src" / "calculator.py").write_text("workspace-fixture")
        (root / "linked").symlink_to(other, target_is_directory=True)
        (root / "leaf").symlink_to(other / "calculator.py")
        target = root / "linked" / "calculator.py"

        def refused(path):
            try:
                read_small(root, path)
            except OSError:
                return True
            return False

        return {
            "lexical_prefix": str(target).startswith(str(root) + "/"),
            "ordinary_read": target.read_text(),
            "safe_read": read_small(root, "src/calculator.py").decode(),
            "ancestor_link_refused": refused("linked/calculator.py"),
            "leaf_link_refused": refused("leaf"),
        }


if __name__ == "__main__":
    print(json.dumps(demonstrate(), ensure_ascii=False))
