"""Trusted local, tenant-scoped content-addressed storage for project snapshots.

Files are published atomically without replacing an existing address. This is
not a remote object-store adapter or an authorization boundary.
"""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from project_manifest import HEX, SUITE, make_manifest, validate_manifest
from workspace_tools import MAX_CONTENT_BYTES, canonical

KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")


def key(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError("invalid scoped key")
    return value


def address(data):
    return hashlib.sha256(data).hexdigest()


class ManifestCAS:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _path(self, tenant, kind, sha):
        if not isinstance(sha, str) or not HEX.fullmatch(sha):
            raise ValueError("invalid content address")
        return self.root / key(tenant) / kind / sha

    def _read(self, tenant, kind, sha, limit):
        path = self._path(tenant, kind, sha)
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit or address(data) != sha:
            raise ValueError("corrupt object")
        return data

    def _put(self, tenant, kind, data, limit):
        if len(data) > limit:
            raise ValueError("object too large")
        sha = address(data)
        path = self._path(tenant, kind, sha)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # No overwrite: concurrent identical writers converge on one object.
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".incoming-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
            if self._read(tenant, kind, sha, limit) != data:
                raise ValueError("object collision")
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            os.unlink(temporary)
        return sha

    def put(self, tenant, payload):
        entries = validate_manifest(payload)
        for file in payload["files"]:
            sha = self._put(tenant, "blobs", file["content"].encode("utf-8"), MAX_CONTENT_BYTES)
            assert sha == file["sha256"]
        manifest = {"suite": SUITE, "manifest_id": payload["manifest_id"], "files": entries}
        return self._put(tenant, "manifests", canonical(manifest).encode("utf-8"), 8192)

    def get(self, tenant, ref):
        compact = json.loads(self._read(tenant, "manifests", ref, 8192))
        if not isinstance(compact, dict) or set(compact) != {"suite", "manifest_id", "files"} or compact["suite"] != SUITE:
            raise ValueError("invalid manifest object")
        if not isinstance(compact["files"], list) or not 1 <= len(compact["files"]) <= 16:
            raise ValueError("invalid manifest entry count")
        files = []
        for entry in compact["files"]:
            if not isinstance(entry, dict) or set(entry) != {"path", "version", "sha256"}:
                raise ValueError("invalid manifest entry")
            data = self._read(tenant, "blobs", entry["sha256"], MAX_CONTENT_BYTES)
            files.append({**entry, "content": data.decode("utf-8")})
        payload = make_manifest(files)
        if compact["manifest_id"] != payload["manifest_id"]:
            raise ValueError("manifest identity mismatch")
        validate_manifest(payload)
        return payload
