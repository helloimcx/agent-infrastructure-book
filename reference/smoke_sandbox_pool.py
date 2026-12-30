"""Run without credentials: python reference/smoke_sandbox_pool.py."""
import json
import tempfile
from contextlib import closing
from pathlib import Path

from manifest_cas import ManifestCAS
from project_manifest import SOURCE_A, SOURCE_B, REPORT, make_manifest, content_digest
from sandbox_pool import LocalProjectDriver, SandboxPool, LeaseLost
from workspace_tools import digest


def source(path, content, version=1):
    return dict(path=path, version=version, sha256=content_digest(content), content=content)


def show_import(pool, cas, lease, accepted, receipt, input_ref, output_ref):
    # This teaching smoke uses synthetic files only. These are actual IDs and
    # digests from the same local Journal and authority, not a second fixture.
    payload = cas.get(lease.tenant, input_ref)
    assert accepted["operation_id"] == receipt["operation_id"]
    assert accepted["execution_id"] == receipt["execution_id"]
    assert accepted["digest"] == receipt["digest"] == digest(payload)
    assert receipt["state"] == "completed"
    assert receipt["result"]["manifest_id"] == payload["manifest_id"]
    assert pool.lookup(lease, receipt["operation_id"]) == receipt
    assert pool.head(lease) == output_ref and input_ref != output_ref
    report = next(f for f in cas.get(lease.tenant, output_ref)["files"] if f["path"] == REPORT)
    content = json.loads(report["content"])
    assert content["manifest_id"] == payload["manifest_id"]
    assert content["status"] == receipt["result"]["status"]
    assert content["exit_code"] == receipt["result"]["exit_code"]
    print(json.dumps({
        "operation_id": receipt["operation_id"], "execution_id": receipt["execution_id"],
        "input_ref": input_ref, "manifest_id": payload["manifest_id"],
        "payload_digest": receipt["digest"], "exit_code": content["exit_code"],
        "report_version": report["version"], "report_sha256": report["sha256"],
        "imported_head": output_ref, "status": content["status"],
    }, sort_keys=True))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);cas=ManifestCAS(root/"cas");driver=LocalProjectDriver(root/"slots")
        with closing(SandboxPool(root/"pool.sqlite",driver,cas,1)) as pool:
            assert pool.reconcile()==[]
            lease=pool.acquire("demo-tenant","demo-run",60)
            print("ready -> leased", lease.resource_id)
            identity=next(row["identity"] for row in pool.states() if row["resource_id"]==lease.resource_id)
            print("assignment", json.dumps({"tenant": lease.tenant, "request_id": lease.request_id,
                "resource_id": lease.resource_id, "epoch": lease.epoch,
                "journal_identity": identity}, sort_keys=True))
            initial=make_manifest([source(SOURCE_B,"def add(a,b): return a+b\n"),source(SOURCE_A,"def add(a,b): return a-b\n")])
            ref=pool.publish_head(lease,None,initial)
            accepted_before=pool.submit_head(lease,"test-before",ref)
            failed=pool.execute_one(lease);assert failed["result"]["status"]=="failed"
            print(failed["result"]["log"].strip())
            first=pool.import_execution_report(lease,"test-before",ref)
            show_import(pool,cas,lease,accepted_before,failed,ref,first)
            files=cas.get(lease.tenant,first)["files"]
            repaired=make_manifest([source(SOURCE_A,"def add(a,b): return a+b\n",2) if f["path"]==SOURCE_A else f for f in files])
            second=pool.publish_head(lease,first,repaired)
            accepted_after=pool.submit_head(lease,"test-after",second)
            passed=pool.execute_one(lease);assert passed["result"]["status"]=="passed"
            print(passed["result"]["log"].strip())
            final_ref=pool.import_execution_report(lease,"test-after",second)
            show_import(pool,cas,lease,accepted_after,passed,second,final_ref)
            assert pool.import_execution_report(lease,"test-after",second)==final_ref
            # Historical replay returns the previous receipt version without
            # rolling back the newer authoritative head.
            assert pool.import_execution_report(lease,"test-before",ref)==first
            assert pool.head(lease)==final_ref
            print("historical replay preserved final head")
            report=next(f for f in cas.get(lease.tenant,final_ref)["files"] if f["path"]==REPORT)
            assert report["version"]==2
            print("head report version",report["version"],"status",json.loads(report["content"])["status"])
            pool.release(lease);assert pool.reconcile()==[];assert pool.reconcile()==[]
            other=pool.acquire("another-tenant","another-run",60)
            assert other.resource_id!=lease.resource_id and pool.lookup(other,"test-before") is None
            other_identity=next(row["identity"] for row in pool.states() if row["resource_id"]==other.resource_id)
            assert other_identity!=identity
            try:
                pool.lookup(lease,"test-before")
            except LeaseLost:
                print("old lease fenced; fresh journal verified")
            else:
                raise AssertionError("retired lease accepted")
            pool.release(other);assert pool.reconcile()==[]


if __name__=="__main__":
    main()
