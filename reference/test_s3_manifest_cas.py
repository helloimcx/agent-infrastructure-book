"""SDK-shaped fixture checks conditional request/response behavior, not live S3."""
import io
import unittest
from s3_manifest_cas import S3ManifestCAS
from test_project_runner import payload

class HTTPError(Exception):
    def __init__(self,status): self.response={"ResponseMetadata":{"HTTPStatusCode":status}}

class Client:
    def __init__(self): self.objects={};self.calls=[];self.conflicts=0;self.fail=None
    def put_object(self,**kw):
        self.calls.append(kw)
        assert kw["IfNoneMatch"]=="*"
        if self.fail: raise HTTPError(self.fail)
        if self.conflicts: self.conflicts-=1;raise HTTPError(409)
        key=(kw["Bucket"],kw["Key"])
        if key in self.objects: raise HTTPError(412)
        self.objects[key]=kw["Body"]
    def get_object(self,**kw): return {"Body":io.BytesIO(self.objects[(kw["Bucket"],kw["Key"])])}

class S3Tests(unittest.TestCase):
    def test_roundtrip_conditional_dedup_namespace(self):
        client=Client();cas=S3ManifestCAS(client,"test-bucket")
        p=payload();ref=cas.put("a",p)
        self.assertEqual(cas.put("a",p),ref);self.assertEqual(cas.get("a",ref),p)
        self.assertEqual(len(client.objects),2)
        with self.assertRaises(KeyError): cas.get("b",ref)
        self.assertEqual(cas.put("b",p),ref);self.assertEqual(len(client.objects),4)
    def test_conflict_retry_and_fail_closed(self):
        client=Client();cas=S3ManifestCAS(client,"test-bucket");client.conflicts=2
        ref=cas.put("a",payload());self.assertEqual(cas.get("a",ref),payload())
        client.fail=501
        with self.assertRaises(HTTPError): cas.put("a",payload())
        self.assertTrue(all(c["IfNoneMatch"]=="*" for c in client.calls))
    def test_corruption_rejected_even_on_existing_address(self):
        client=Client();cas=S3ManifestCAS(client,"test-bucket");ref=cas.put("a",payload())
        blob=next(k for k in client.objects if "/blobs/" in k[1]);client.objects[blob]=b"bad"
        with self.assertRaises(ValueError): cas.get("a",ref)
        with self.assertRaises(ValueError): cas.put("a",payload())
