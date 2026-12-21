import unittest
from copy import deepcopy
from unittest.mock import patch
from recovery_readiness import CHECKS,TABLES,VERSION,compare,fingerprint

def manifest():
    return {"version":VERSION,"tenant":"alpha","scope":"cell_metadata_only",
            "tables":{t[0]:fingerprint([]) for t in TABLES},
            "checks":dict.fromkeys(CHECKS,0),"metadata_quiescent":True}

class ReadinessTests(unittest.TestCase):
    def test_equal_is_not_permission_to_resume(self):
        result=compare(manifest(),manifest())
        self.assertTrue(result["metadata_match"])
        self.assertFalse(result["automatic_resume_authorized"])

    def test_equal_with_unsettled_effects(self):
        source=manifest()
        source["checks"]["unsettled_usage"]=1
        source["metadata_quiescent"]=False
        self.assertTrue(compare(source,deepcopy(source))["metadata_match"])
        self.assertFalse(compare(source,source)["restored_metadata_quiescent"])

    def test_modified_table_and_check(self):
        source=manifest()
        target=deepcopy(source)
        target["tables"]["runs"]=fingerprint([("run","queued")])
        target["checks"]["nonterminal_runs"]=1
        target["metadata_quiescent"]=False
        result=compare(source,target)
        self.assertFalse(result["metadata_match"])
        self.assertEqual(result["changed_tables"],["runs"])
        self.assertEqual(result["changed_checks"],["nonterminal_runs"])

    def test_reject_other_cell_or_partial_manifest(self):
        source=manifest()
        target=deepcopy(source)
        target["tenant"]="beta"
        with self.assertRaises(ValueError):compare(source,target)
        del source["tables"]["runs"]
        with self.assertRaises(ValueError):compare(source,source)

    def test_fingerprint_order_and_bound(self):
        self.assertNotEqual(fingerprint([("a",),("b",)]),fingerprint([("b",),("a",)]))
        self.assertNotEqual(fingerprint([("ab",),("c",)]),fingerprint([("a",),("bc",)]))
        with patch("recovery_readiness.MAX_ROWS",1):
            with self.assertRaises(ValueError):fingerprint([("a",),("b",)])
