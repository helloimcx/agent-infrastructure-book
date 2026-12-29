"""Local two-store file snapshot publication demo, not a VM or network restore.

Uses the bounded ManifestCAS and actual temporary files. Copies objects in a
deliberately unsafe order to show why manifest visibility alone is insufficient.
"""
import json
import shutil
import tempfile
from pathlib import Path

from manifest_cas import ManifestCAS
from project_manifest import SOURCE_A, SOURCE_B, make_manifest, materialize
from smoke_sandbox_pool import source


def run_demo():
    with tempfile.TemporaryDirectory(prefix="miniagent-publication-") as tmp:
        root = Path(tmp)
        local = ManifestCAS(root / "source")
        target = ManifestCAS(root / "target")
        tenant = "synthetic"
        base = make_manifest([
            source(SOURCE_B, "def add(a,b): return a+b\n"),
            source(SOURCE_A, "def add(a,b): return a-b\n"),
        ])
        ref = local.put(tenant, base)
        blob_dir = local.root / tenant / "blobs"
        counts = [len(list(blob_dir.iterdir()))]
        fixed = make_manifest([
            base["files"][0], source(SOURCE_A, "def add(a,b): return a+b\n", 2),
        ])
        fixed_ref = local.put(tenant, fixed)
        counts.append(len(list(blob_dir.iterdir())))

        def transfer(kind, address):
            src = local.root / tenant / kind / address
            dst = target.root / tenant / kind / address
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            return dst

        # A manifest and one of its two dependencies become visible first.
        manifest_path = transfer("manifests", ref)
        manifest_visible_before_blobs = manifest_path.is_file()
        digests = sorted({entry["sha256"] for entry in base["files"]})
        transfer("blobs", digests[0])
        try:
            target.get(tenant, ref)
        except FileNotFoundError:
            partial_rejected = True
        else:
            partial_rejected = False

        last_blob = transfer("blobs", digests[1])
        restored = target.get(tenant, ref)
        directory = root / "restored"
        directory.mkdir()
        materialize(restored, directory)
        bytes_match = all((directory / f["path"]).read_bytes() == f["content"].encode("utf-8")
                          for f in base["files"])

        # Corrupt only the target fixture, then verify the content address.
        last_blob.write_bytes(b"synthetic corruption")
        try:
            target.get(tenant, ref)
        except ValueError as exc:
            corrupt_rejected = "corrupt object" in str(exc)
        else:
            corrupt_rejected = False
        return {
            "manifest_visible_before_blobs": manifest_visible_before_blobs,
            "partial_restore_rejected": partial_rejected,
            "restored_manifest_matches": restored == base,
            "materialized_bytes_match": bytes_match,
            "corrupt_restore_rejected": corrupt_rejected,
            "source_unaffected": local.get(tenant, ref) == base
                and local.get(tenant, fixed_ref) == fixed,
            "source_blob_counts": counts,
            "version_refs_different": ref != fixed_ref,
        }


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
