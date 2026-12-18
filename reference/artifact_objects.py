"""Conditional object publication and verified readback; SDK credentials stay in broker."""
import hashlib
import time
from contextlib import closing
from remote_sandbox import id_arg
from tenant_contract import identifier,HEX

LIMIT=262144


def object_key(tenant,rid,sha):
    id_arg(rid)
    if not isinstance(sha,str) or not HEX.fullmatch(sha):raise ValueError("invalid digest")
    return f"deliveries/{identifier(tenant)}/{rid}/{sha}.json"


def sha256(data):return hashlib.sha256(data).hexdigest()


class ArtifactObjects:
    def __init__(self,client,bucket,tenant):
        self.client,self.bucket,self.tenant=client,bucket,identifier(tenant)

    def key(self,rid,sha):return object_key(self.tenant,rid,sha)

    def read(self,rid,sha,size):
        if type(size) is not int or not 1<=size<=LIMIT:raise ValueError("invalid artifact size")
        result=self.client.get_object(Bucket=self.bucket,Key=self.key(rid,sha))
        with closing(result["Body"]) as body:data=body.read(size+1)
        if not isinstance(data,bytes) or len(data)!=size or sha256(data)!=sha:raise ValueError("artifact integrity failure")
        return data

    def publish(self,rid,sha,data):
        if not isinstance(data,bytes) or not 1<=len(data)<=LIMIT or sha256(data)!=sha:raise ValueError("invalid artifact data")
        key=self.key(rid,sha)
        # Only conditional creation; an uncertain transport result must not
        # trigger an unconditional overwrite. A subsequent request can safely retry.
        for attempt in range(3):
            try:
                self.client.put_object(Bucket=self.bucket,Key=key,Body=data,ContentType="application/json",IfNoneMatch="*")
                break
            except Exception as e:
                status=getattr(e,"response",{}).get("ResponseMetadata",{}).get("HTTPStatusCode")
                if status==412:break
                if status!=409 or attempt==2:raise
                time.sleep(.05*(attempt+1))
        if self.read(rid,sha,len(data))!=data:raise ValueError("immutable artifact collision")
        return len(data)
