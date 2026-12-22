import unittest
from dataclasses import replace

from external_recovery_evidence import (
    Artifact, ExternalEvidence, Operation, RecoveredLedger, Scope, assess,
)


class ExternalRecoveryEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope("alpha", "provider-generation-4", "restore-marker-to-audit-cut")
        self.o2 = Operation("R1:O2", "sandbox-1", "exec-2", "command-2-digest", "completed")
        self.o3 = Operation("R1:O3", "sandbox-1", "exec-3", "command-3-digest", "completed")
        self.artifact = Artifact("alpha/report.json", "v2", "artifact-digest")
        self.ledger = RecoveredLedger(self.scope, (self.o2,), (self.artifact,))
        self.evidence = ExternalEvidence(self.scope, True, True, (self.o2,), (self.artifact,))

    def check(self, evidence, expected, ledger=None):
        ledger = self.ledger if ledger is None else ledger
        before = (repr(ledger), repr(evidence))
        report = assess(ledger, evidence)
        self.assertEqual({f.kind for f in report.findings}, set(expected))
        self.assertEqual(report.verdict, "HOLD" if expected else "EVIDENCE_MATCHED")
        self.assertFalse(report.resume_allowed)
        self.assertEqual((repr(ledger), repr(evidence)), before)
        self.assertEqual(assess(ledger, evidence), report)
        return report

    def test_matching_original_receipt_is_not_resume_authorization(self):
        self.check(self.evidence, set())

    def test_external_only_operation_survives_database_rollback(self):
        report = self.check(replace(self.evidence, operations=(self.o2, self.o3)),
                            {"external_only_operation"})
        self.assertEqual(report.findings[0].key, self.o3.operation_id)

    def test_partial_audit_and_missing_rows_do_not_prove_nonexecution(self):
        self.check(replace(self.evidence, provider_complete=False, storage_complete=False,
                           operations=(), current_objects=()),
                   {"incomplete_provider_coverage", "incomplete_storage_coverage",
                    "missing_receipt", "missing_object_evidence"})

    def test_provider_generation_change_blocks_before_matching_receipts(self):
        self.check(replace(self.evidence, scope=replace(self.scope, provider_generation="new")),
                   {"scope_mismatch"})

    def test_duplicate_receipt_is_not_silently_overwritten(self):
        self.check(replace(self.evidence, operations=(self.o2, self.o2)), {"ambiguous_evidence"})

    def test_mismatched_execution_or_resource_is_not_adopted(self):
        for field in ("resource_id", "execution_id", "digest"):
            with self.subTest(field=field):
                changed = replace(self.o2, **{field: "different"})
                self.check(replace(self.evidence, operations=(changed,)), {"receipt_mismatch"})

    def test_matching_nonterminal_receipt_still_holds(self):
        pending = replace(self.o2, state="running")
        self.check(replace(self.evidence, operations=(pending,)), {"receipt_nonterminal"},
                   replace(self.ledger, operations=(pending,)))

    def test_new_object_version_even_with_same_digest_is_not_adopted(self):
        self.check(replace(self.evidence, current_objects=(replace(self.artifact, version="v3"),)),
                   {"object_version_or_digest_mismatch"})

    def test_changed_digest_under_same_version_is_not_accepted(self):
        self.check(replace(self.evidence, current_objects=(replace(self.artifact, digest="changed"),)),
                   {"object_version_or_digest_mismatch"})

    def test_current_delete_marker_preserves_uncertainty(self):
        marker = Artifact(self.artifact.key, "v3", "", current_is_delete_marker=True)
        self.check(replace(self.evidence, current_objects=(marker,)), {"current_delete_marker"})

    def test_unexpected_object_does_not_become_new_ledger_entry(self):
        extra = Artifact("alpha/unexpected", "v5", "other-digest")
        self.check(replace(self.evidence, current_objects=(self.artifact, extra)),
                   {"external_only_object"})


if __name__ == "__main__":
    unittest.main()
