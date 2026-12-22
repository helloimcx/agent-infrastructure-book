"""Read-only Stage 35 comparison of exported metadata; never authorizes execution."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Scope:
    cell: str
    provider_generation: str
    recovery_window: str


@dataclass(frozen=True)
class Operation:
    operation_id: str
    resource_id: str
    execution_id: str
    digest: str
    state: str


@dataclass(frozen=True)
class Artifact:
    key: str
    version: str
    digest: str
    current_is_delete_marker: bool = False


@dataclass(frozen=True)
class RecoveredLedger:
    scope: Scope
    operations: tuple[Operation, ...]
    artifacts: tuple[Artifact, ...]


@dataclass(frozen=True)
class ExternalEvidence:
    scope: Scope
    # Completeness is an input from the exporter, not inferred from row count.
    provider_complete: bool
    storage_complete: bool
    operations: tuple[Operation, ...]
    current_objects: tuple[Artifact, ...]


@dataclass(frozen=True)
class Finding:
    kind: str
    key: str


@dataclass(frozen=True)
class Assessment:
    findings: tuple[Finding, ...]
    resume_allowed: bool = field(default=False, init=False)

    @property
    def verdict(self):
        return "HOLD" if self.findings else "EVIDENCE_MATCHED"


def _index(records, field):
    indexed = {}
    for record in records:
        key = getattr(record, field)
        if not key or key in indexed:
            raise ValueError(f"missing or duplicate {field}")
        indexed[key] = record
    return indexed


def assess(ledger: RecoveredLedger, evidence: ExternalEvidence) -> Assessment:
    if any(not value for value in (ledger.scope.cell, ledger.scope.provider_generation,
                                    ledger.scope.recovery_window)) or ledger.scope != evidence.scope:
        return Assessment((Finding("scope_mismatch", "snapshot"),))
    try:
        local = _index(ledger.operations, "operation_id")
        remote = _index(evidence.operations, "operation_id")
        expected = _index(ledger.artifacts, "key")
        observed = _index(evidence.current_objects, "key")
    except ValueError:
        return Assessment((Finding("ambiguous_evidence", "snapshot"),))

    findings = []
    if evidence.provider_complete is not True:
        findings.append(Finding("incomplete_provider_coverage", "snapshot"))
    if evidence.storage_complete is not True:
        findings.append(Finding("incomplete_storage_coverage", "snapshot"))
    for oid, wanted in sorted(local.items()):
        actual = remote.get(oid)
        if actual is None:
            findings.append(Finding("missing_receipt", oid))
        elif (not all((wanted.resource_id, wanted.execution_id, wanted.digest))
              or actual != wanted):
            findings.append(Finding("receipt_mismatch", oid))
        elif actual.state not in {"completed", "canceled", "timed_out"}:
            findings.append(Finding("receipt_nonterminal", oid))
    findings.extend(Finding("external_only_operation", oid) for oid in sorted(remote.keys() - local.keys()))
    for key, wanted in sorted(expected.items()):
        actual = observed.get(key)
        if actual is None:
            findings.append(Finding("missing_object_evidence", key))
        elif actual.current_is_delete_marker:
            findings.append(Finding("current_delete_marker", key))
        elif not all((wanted.version, wanted.digest)) or actual != wanted:
            findings.append(Finding("object_version_or_digest_mismatch", key))
    findings.extend(Finding("external_only_object", key) for key in sorted(observed.keys() - expected.keys()))
    return Assessment(tuple(findings))
