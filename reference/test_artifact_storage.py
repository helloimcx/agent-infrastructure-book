"""Real PG RLS and MinIO prefix permissions using the broker's restricted principals."""
import json
import os
import unittest
import uuid
from contextlib import closing
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from psycopg import errors,sql
from pg_store import open_db
from secure_cell_db import assert_login,scoped_dsn,role_for
from tenant_contract import schema_for
from artifact_objects import ArtifactObjects,object_key,sha256


class StorageSecurityTests(unittest.TestCase):
    def test_real_rls_and_prefix_acl(self):
        passwords=json.loads(os.environ["AGENT_ARTIFACT_DB_PASSWORDS"]);creds=json.loads(os.environ["AGENT_ARTIFACT_S3_CREDENTIALS"])
        clients={t:boto3.client("s3",endpoint_url=os.environ["AGENT_ARTIFACT_S3_ENDPOINT"],region_name="us-east-1",
                    aws_access_key_id=c["access_key"],aws_secret_access_key=c["secret_key"],config=Config(s3={"addressing_style":"path"})) for t,c in creds.items()}
        rows={};bucket=os.environ["AGENT_ARTIFACT_BUCKET"]
        for t in ("alpha","beta"):
            ds=scoped_dsn(os.environ["AGENT_PG_DSN"],t,"artifact",passwords[t]);other="beta" if t=="alpha" else "alpha"
            with closing(open_db(ds,schema_for(t))) as db:
                assert_login(db,t,"artifact")
                r=db.execute("SELECT tenant,run_id,bundle_digest,size_bytes FROM agent_artifacts.catalog").fetchall()
                self.assertEqual(len(r),1);self.assertEqual(r[0][0],t);rows[t]=r[0]
                self.assertEqual(db.execute("SELECT * FROM agent_artifacts.catalog WHERE tenant=%s",(other,)).fetchall(),[])
                with self.assertRaises(errors.InsufficientPrivilege):db.execute("INSERT INTO agent_artifacts.catalog VALUES(%s,%s,%s,1)",(other,uuid.uuid4().hex,"f"*64))
                with self.assertRaises(errors.InsufficientPrivilege):db.execute("DELETE FROM agent_artifacts.catalog")
                with self.assertRaises(errors.InsufficientPrivilege):db.execute(sql.SQL("SELECT * FROM {}.verified_deliveries").format(sql.Identifier(schema_for(other))))
                with self.assertRaises(errors.InsufficientPrivilege):db.execute("UPDATE runs SET state='failed'")
        for t in ("alpha","beta"):
            other="beta" if t=="alpha" else "alpha";row=rows[t];cross=rows[other];c=clients[t]
            obj=ArtifactObjects(c,bucket,t)
            self.assertEqual(sha256(obj.read(row[1],row[2],row[3])),row[2])
            for action in (
                lambda:c.get_object(Bucket=bucket,Key=object_key(other,cross[1],cross[2])),
                lambda:c.put_object(Bucket=bucket,Key=object_key(other,uuid.uuid4().hex,"f"*64),Body=b"x",IfNoneMatch="*"),
                lambda:c.delete_object(Bucket=bucket,Key=object_key(t,row[1],row[2])),
                lambda:c.list_objects_v2(Bucket=bucket),
            ):
                with self.assertRaises(ClientError) as caught:action()
                self.assertEqual(caught.exception.response["ResponseMetadata"]["HTTPStatusCode"],403)
            # Fixture-only corrupted object at a new synthetic address, never a delivered bundle.
            rid=uuid.uuid4().hex;data=b"expected";sha=sha256(data)
            c.put_object(Bucket=bucket,Key=object_key(t,rid,sha),Body=b"corrupt",IfNoneMatch="*")
            with self.assertRaises(ValueError):obj.publish(rid,sha,data)
        print("Database RLS filters cross-tenant catalog; real S3 prefixes reject cross read/write, list/delete and corrupted-object publication",flush=True)


if __name__=="__main__":unittest.main()
