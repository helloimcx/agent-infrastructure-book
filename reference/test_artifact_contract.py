import io
import unittest
from artifact_ticket import Tickets
from artifact_objects import ArtifactObjects,object_key,sha256
from tenant_contract import Principal


class HTTPError(Exception):
    def __init__(self,status):self.response={"ResponseMetadata":{"HTTPStatusCode":status}}


class Client:
    def __init__(self):self.objects={};self.calls=[]
    def put_object(self,**kw):
        self.calls.append(kw);assert kw["IfNoneMatch"]=="*"
        k=kw["Key"]
        if k in self.objects:raise HTTPError(412)
        self.objects[k]=kw["Body"]
    def get_object(self,**kw):return {"Body":io.BytesIO(self.objects[kw["Key"]])}


class ContractTests(unittest.TestCase):
    def test_ticket_signature_scope_and_expiry(self):
        now=[100];tickets=Tickets(b"x"*32,60,lambda:now[0]);a=Principal("alpha","alice","repo");rid="a"*32;sha="b"*64
        t,e=tickets.issue(a,rid,sha);self.assertEqual(e,160);self.assertEqual(tickets.verify(t,a),(rid,sha))
        for p in (Principal("beta","alice","repo"),Principal("alpha","bob","repo"),Principal("alpha","alice","other")):
            with self.assertRaises(ValueError):tickets.verify(t,p)
        payload,sig=t.split(".");bad=payload+"."+("A" if sig[0]!="A" else "B")+sig[1:]
        with self.assertRaises(ValueError):tickets.verify(bad,a)
        with self.assertRaises(ValueError):Tickets(b"z"*32,60,lambda:now[0]).verify(t,a)
        now[0]=160
        with self.assertRaises(ValueError):tickets.verify(t,a)

    def test_conditional_readback_and_corruption(self):
        c=Client();a=ArtifactObjects(c,"bucket","alpha");b=ArtifactObjects(c,"bucket","beta");rid="a"*32;data=b'{"value":1}';sha=sha256(data)
        self.assertEqual(a.publish(rid,sha,data),len(data));a.publish(rid,sha,data)
        self.assertEqual(len(c.objects),1);self.assertEqual(a.read(rid,sha,len(data)),data)
        with self.assertRaises(KeyError):b.read(rid,sha,len(data))
        b.publish(rid,sha,data);self.assertEqual(len(c.objects),2)
        c.objects[object_key("alpha",rid,sha)]=b"corrupt"
        with self.assertRaises(ValueError):a.publish(rid,sha,data)
        with self.assertRaises(ValueError):a.read(rid,sha,len(data))
        self.assertEqual(c.objects[object_key("alpha",rid,sha)],b"corrupt")
        self.assertTrue(all(k["IfNoneMatch"]=="*" for k in c.calls))

    def test_lost_put_ack_reuses_verified_object(self):
        class LostAckClient(Client):
            def put_object(self, **kw):
                new = kw["Key"] not in self.objects
                super().put_object(**kw)
                if new:
                    raise TimeoutError("fixture: write persisted, response lost")

        client = LostAckClient()
        artifact = ArtifactObjects(client, "bucket", "alpha")
        rid = "a" * 32
        data = b'{"test":"passed"}'
        digest = sha256(data)
        with self.assertRaises(TimeoutError):
            artifact.publish(rid, digest, data)
        self.assertEqual(len(client.objects), 1)
        self.assertEqual(artifact.publish(rid, digest, data), len(data))
        self.assertEqual(artifact.read(rid, digest, len(data)), data)
        self.assertEqual(len(client.objects), 1)
        self.assertEqual(len(client.calls), 2)
        self.assertTrue(all(c["IfNoneMatch"] == "*" for c in client.calls))

    def test_object_address(self):
        for tenant in ("../alpha","alpha/other",""):
            with self.assertRaises(ValueError):object_key(tenant,"a"*32,"b"*64)
        with self.assertRaises(ValueError):object_key("alpha","../run","b"*64)


if __name__=="__main__":unittest.main()
