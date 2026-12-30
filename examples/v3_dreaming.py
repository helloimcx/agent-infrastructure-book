"""Typed synthetic evidence + versioned memory; no actual LLM or ACL service.

The trusted observer supplies already interpreted facts, not an arbitrary
document or text from a model. A candidate cannot create or edit evidence.
Each returned note is a checked snapshot, not perpetual authorization.
"""
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from v3_projections import Conflict, MemoryAuthority


class EvidenceRejected(ValueError):
    pass


@dataclass(frozen=True)
class Candidate:
    tenant: str
    scope: str
    memory_id: str
    expected: int
    source_id: str
    source_version: int
    content: str

    @property
    def key(self):
        return (self.tenant, self.scope, self.memory_id)


@dataclass(frozen=True)
class Selection:
    items: tuple
    units: int


def render_note(item):
    # Entire serialized data record plus newline, not only its claim.
    return json.dumps({"id": item.memory_id, "tenant": item.tenant, "scope": item.scope,
                       "version": item.version, "source": json.loads(item.source),
                       "claim": item.content}, ensure_ascii=False, separators=(",", ":")) + "\n"


class DreamingGate:
    def __init__(self, path):
        self.store = MemoryAuthority(path)
        self.store.db.execute("""CREATE TABLE IF NOT EXISTS evidence (
            tenant TEXT, scope TEXT, fact_id TEXT, source_id TEXT,
            generation INTEGER NOT NULL, kind TEXT NOT NULL, content TEXT,
            PRIMARY KEY(tenant,scope,fact_id,source_id))""")

    def close(self):
        self.store.close()

    def evidence(self, tenant, scope, fact_id, source_id):
        return self.store.db.execute("""SELECT generation,kind,content FROM evidence
            WHERE tenant=? AND scope=? AND fact_id=? AND source_id=?""",
            (tenant, scope, fact_id, source_id)).fetchone()

    def record_evidence(self, tenant, scope, fact_id, source_id, expected, kind, content):
        # Only the trusted observer calls this; candidates have NO access.
        if not all((tenant, scope, fact_id, source_id)):
            raise ValueError("identity required")
        if kind not in ("observation", "user_confirmation", "inference", "revoked"):
            raise ValueError("invalid evidence kind")
        if (kind == "revoked") != (content is None):
            raise ValueError("revocation requires no content")
        with self.store.transaction():
            old = self.evidence(tenant, scope, fact_id, source_id)
            revision = old[0] if old else 0
            if revision != expected:
                raise Conflict("stale evidence generation")
            self.store.db.execute("""INSERT INTO evidence VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(tenant,scope,fact_id,source_id) DO UPDATE SET
                generation=excluded.generation,kind=excluded.kind,content=excluded.content""",
                (tenant, scope, fact_id, source_id, revision+1, kind, content))

    def _valid(self, key, source_id, generation, content):
        row = self.evidence(*key, source_id)
        return (row is not None and row[0] == generation
                and row[1] in ("observation", "user_confirmation") and row[2] == content)

    def accept(self, candidate, fail=False):
        # Trusted caller has already authorized the scope and permission to publish.
        # The source, current memory, and outbox are in ONE SQLite transaction.
        with self.store.transaction():
            old = self.store.current(*candidate.key)
            if (old.version if old else 0) != candidate.expected:
                raise Conflict("stale memory revision")
            if old and old.content is None:
                # This fixture deliberately has no automatic resurrection path.
                raise EvidenceRejected("withdrawn memory needs separate explicit approval")
            if not self._valid(candidate.key, candidate.source_id,
                               candidate.source_version, candidate.content):
                raise EvidenceRejected("missing, stale, revoked, or unequal evidence")
            source = json.dumps([candidate.source_id, candidate.source_version])
            return self.store._publish_in_transaction(
                *candidate.key, candidate.expected, candidate.content, source, fail)

    def withdraw(self, tenant, scope, fact_id, expected):
        # Trusted user-authorized operation, not a capability for the candidate.
        return self.store.publish(tenant, scope, fact_id, expected, None, None)

    def select(self, tenant, scope, ranked_ids, budget):
        # The real caller would resolve authorization and ranked candidates.
        # A transaction makes the evidence and memory read one coherent snapshot.
        if type(budget) is not int or budget < 0:
            raise ValueError("invalid character budget")
        selected, units = [], 0
        with self.store.transaction():
            for fact_id in dict.fromkeys(ranked_ids):
                item = self.store.current(tenant, scope, fact_id)
                if not item or item.content is None:
                    continue
                source_id, generation = json.loads(item.source)
                if not self._valid(item.key, source_id, generation, item.content):
                    continue
                cost = len(render_note(item))
                if units + cost <= budget:
                    selected.append(item)
                    units += cost
        return Selection(tuple(selected), units)


def run_demo():
    # Same authoritative source snapshots and scripted tasks for all strategies.
    scores = {name: dict(correct=0, fact_reads=0, authority_checks=0)
              for name in ("raw_only", "stale_notes", "verified_notes")}
    with TemporaryDirectory() as tmp:
        gate = DreamingGate(Path(tmp) / "memory.db")
        key = ("T1", "repo-A", "python")
        other = ("T2", "repo-A", "python")
        try:
            gate.record_evidence(*key, "config", 0, "observation", "Python 3.12")
            original = gate.accept(Candidate(*key, 0, "config", 1, "Python 3.12"))
            gate.record_evidence(*other, "config", 0, "observation", "Python 3.10")

            def raw_fact(scope):
                evidence = gate.evidence(*scope, "config")
                return evidence[2] if evidence and evidence[1] == "observation" else None

            def trial(scope, truth):
                scores["raw_only"]["fact_reads"] += 1
                raw = raw_fact(scope)
                # Deliberately unsafe cache: no scope, version or source check.
                stale = original.content
                scores["verified_notes"]["authority_checks"] += 1
                selection = gate.select(scope[0], scope[1], [scope[2]], 500)
                if selection.items:
                    verified = selection.items[0].content
                else:
                    scores["verified_notes"]["fact_reads"] += 1
                    verified = raw_fact(scope)
                for label, value in zip(scores, (raw, stale, verified)):
                    scores[label]["correct"] += int(value == truth)

            trial(key, "Python 3.12")
            gate.record_evidence(*key, "config", 1, "observation", "Python 3.13")
            trial(key, "Python 3.13")
            trial(other, "Python 3.10")
            gate.record_evidence(*key, "config", 2, "revoked", None)
            trial(key, None)
        finally:
            gate.close()
    return scores


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2))
