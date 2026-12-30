import unittest
from v3_snapshot_publication import run_demo


class SnapshotPublicationTests(unittest.TestCase):
    def test_manifest_visibility_is_not_restore_readiness(self):
        report = run_demo()
        self.assertTrue(report["manifest_visible_before_blobs"])
        self.assertTrue(report["partial_restore_rejected"])
        self.assertTrue(report["restored_manifest_matches"])
        self.assertTrue(report["materialized_bytes_match"])
        self.assertTrue(report["corrupt_restore_rejected"])
        self.assertTrue(report["source_unaffected"])
        self.assertEqual(report["source_blob_counts"], [2, 2])
        self.assertTrue(report["version_refs_different"])
