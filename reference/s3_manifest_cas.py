"""Optional S3-compatible CAS using a caller-supplied boto3-shaped client.

Requires conditional PutObject support; never falls back to unconditional PUT.
The driver/runner never receives object-store credentials.
"""
import re
import time
from contextlib import closing

from manifest_cas import ManifestCAS, address, key
from project_manifest import HEX


class S3ManifestCAS(ManifestCAS):
    def __init__(self,client,bucket,prefix="agent-project-v1"):
        if not isinstance(bucket,str) or not bucket or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]",bucket):
            raise ValueError("invalid bucket")
        self.client,self.bucket,self.prefix=client,bucket,key(prefix)

    def _object(self,tenant,kind,sha):
        if kind not in ("blobs","manifests") or not isinstance(sha,str) or not HEX.fullmatch(sha):
            raise ValueError("invalid object address")
        return f"{self.prefix}/{key(tenant)}/{kind}/{sha}"

    def _read(self,tenant,kind,sha,limit):
        result=self.client.get_object(Bucket=self.bucket,Key=self._object(tenant,kind,sha))
        with closing(result["Body"]) as body:
            data=body.read(limit+1)
        if not isinstance(data,bytes) or len(data)>limit or address(data)!=sha:
            raise ValueError("invalid object content")
        return data

    def _put(self,tenant,kind,data,limit):
        if len(data)>limit: raise ValueError("object too large")
        sha=address(data);obj=self._object(tenant,kind,sha)
        for attempt in range(3):
            try:
                self.client.put_object(Bucket=self.bucket,Key=obj,Body=data,IfNoneMatch="*")
                break
            except Exception as exc:
                status=getattr(exc,"response",{}).get("ResponseMetadata",{}).get("HTTPStatusCode")
                if status==412: break
                if status!=409 or attempt==2: raise
                time.sleep(.05*(attempt+1))
        if self._read(tenant,kind,sha,limit)!=data: raise ValueError("object collision")
        return sha
