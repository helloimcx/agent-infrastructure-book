"""Provider boundary; local journal and opt-in, fixed-command E2B transport."""
import base64
import json
import re
import shlex
from typing import Protocol

from project_manifest import validate_manifest
from workspace_tools import digest, canonical


class ProjectProvider(Protocol):
    identity: str
    def submit(self,oid,sha,payload): ...
    def lookup(self,oid): ...
    def cancel(self,oid,sha,payload): ...


class E2BProjectProvider:
    # Deployment is explicit. Do not create/recreate a journal or start an
    # arbitrary command on a missing Sandbox. Provider identity pins both IDs.
    def __init__(self,sandbox_id,journal_id,connect=None):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",sandbox_id) or not re.fullmatch(r"[a-f0-9]{32}",journal_id):
            raise ValueError("invalid sandbox or journal identity")
        self.sandbox_id,self.journal_id=sandbox_id,journal_id
        self.identity=f"e2b-project:{sandbox_id}:{journal_id}"
        if connect is None:
            from e2b import Sandbox
            connect=Sandbox.connect
        self.connect=connect

    def _rpc(self,action,oid=None,sha=None,payload=None):
        req={"journal_id":self.journal_id,"action":action}
        if action!="check":
            if not isinstance(oid,str) or not re.fullmatch(r"[A-Za-z0-9:_-]{1,160}",oid):
                raise ValueError("invalid operation identity")
            req["operation_id"]=oid
        if action in ("submit","cancel"):
            validate_manifest(payload)
            if digest(payload)!=sha:
                raise ValueError("invalid manifest binding")
            req.update(digest=sha,payload=payload)
        encoded=base64.b64encode(canonical(req).encode("utf-8")).decode("ascii")
        if len(encoded)>262144:
            raise ValueError("request too large")
        sandbox=self.connect(self.sandbox_id)
        if sandbox.sandbox_id!=self.sandbox_id:
            raise ValueError("sandbox identity mismatch")
        # The remote operator installs this exact trusted program and launches
        # project_runner separately. No model-provided shell command.
        command=shlex.join(["python3","/opt/agent-book/project_rpc.py","--directory","/var/lib/agent-book-project",
                            "--request",encoded])
        response=sandbox.commands.run(command,timeout=15)
        if response.exit_code!=0 or len(response.stdout)>16384:
            raise RuntimeError("invalid remote response")
        result=json.loads(response.stdout)
        if not isinstance(result,dict) or set(result)!={"journal_id","observation"} or result["journal_id"]!=self.journal_id:
            raise ValueError("remote journal identity mismatch")
        return result["observation"]

    def check(self):
        if self._rpc("check") is not None:
            raise ValueError("invalid check response")

    def submit(self,oid,sha,payload):
        return self._rpc("submit",oid,sha,payload)

    def lookup(self,oid):
        return self._rpc("lookup",oid)

    def cancel(self,oid,sha,payload):
        return self._rpc("cancel",oid,sha,payload)
