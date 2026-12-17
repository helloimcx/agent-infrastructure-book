"""Run-scoped immutable command payload CAS; separate manifest namespace."""
import json
from command_contract import validate_command
from manifest_cas import ManifestCAS
from workspace_tools import MAX_CONTENT_BYTES,canonical


class CommandCAS(ManifestCAS):
    def put(self,tenant,payload):
        entries=validate_command(payload)
        for f in payload["files"]:
            if self._put(tenant,"blobs",f["content"].encode(),MAX_CONTENT_BYTES)!=f["sha256"]:raise ValueError("blob identity mismatch")
        envelope={**payload,"files":entries}
        return self._put(tenant,"command-manifests",canonical(envelope).encode(),8192)

    def get(self,tenant,ref):
        envelope=json.loads(self._read(tenant,"command-manifests",ref,8192))
        if not isinstance(envelope,dict) or not isinstance(envelope.get("files"),list) or not 1<=len(envelope["files"])<=16:raise ValueError("invalid command manifest")
        files=[]
        for e in envelope["files"]:
            if not isinstance(e,dict) or set(e)!={"path","sha256","version"}:raise ValueError("invalid command file entry")
            data=self._read(tenant,"blobs",e["sha256"],MAX_CONTENT_BYTES)
            files.append({**e,"content":data.decode("utf-8")})
        payload={**envelope,"files":files};validate_command(payload);return payload
