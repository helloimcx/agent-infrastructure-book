"""Run without credentials: python reference/smoke_sandbox_pool.py."""
import json
import tempfile
from contextlib import closing
from pathlib import Path

from manifest_cas import ManifestCAS
from project_manifest import SOURCE_A, SOURCE_B, REPORT, make_manifest, content_digest
from sandbox_pool import LocalProjectDriver, SandboxPool, LeaseLost


def source(path, content, version=1):
    return dict(path=path, version=version, sha256=content_digest(content), content=content)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);cas=ManifestCAS(root/"cas");driver=LocalProjectDriver(root/"slots")
        with closing(SandboxPool(root/"pool.sqlite",driver,cas,1)) as pool:
            assert pool.reconcile()==[]
            lease=pool.acquire("demo-tenant","demo-run",60)
            print("ready -> leased", lease.resource_id)
            initial=make_manifest([source(SOURCE_B,"def add(a,b): return a+b\n"),source(SOURCE_A,"def add(a,b): return a-b\n")])
            ref=pool.publish_head(lease,None,initial)
            pool.submit_head(lease,"test-before",ref)
            failed=pool.execute_one(lease);assert failed["result"]["status"]=="failed"
            print(failed["result"]["log"].strip())
            first=pool.import_execution_report(lease,"test-before",ref)
            files=cas.get(lease.tenant,first)["files"]
            repaired=make_manifest([source(SOURCE_A,"def add(a,b): return a+b\n",2) if f["path"]==SOURCE_A else f for f in files])
            second=pool.publish_head(lease,first,repaired)
            pool.submit_head(lease,"test-after",second)
            passed=pool.execute_one(lease);assert passed["result"]["status"]=="passed"
            print(passed["result"]["log"].strip())
            final_ref=pool.import_execution_report(lease,"test-after",second)
            assert pool.import_execution_report(lease,"test-after",second)==final_ref
            report=next(f for f in cas.get(lease.tenant,final_ref)["files"] if f["path"]==REPORT)
            assert report["version"]==2
            print("head report version",report["version"],"status",json.loads(report["content"])["status"])
            pool.release(lease);assert pool.reconcile()==[];assert pool.reconcile()==[]
            other=pool.acquire("another-tenant","another-run",60)
            assert other.resource_id!=lease.resource_id and pool.lookup(other,"test-before") is None
            try:
                pool.lookup(lease,"test-before")
            except LeaseLost:
                print("old lease fenced; fresh journal verified")
            else:
                raise AssertionError("retired lease accepted")
            pool.release(other);assert pool.reconcile()==[]


if __name__=="__main__":
    main()
