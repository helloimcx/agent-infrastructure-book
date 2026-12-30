"""One bounded fixture: current policy + lease + approval + admission transaction.

The caller passes already authenticated principal/lease values. The trusted
operator/user APIs are not model tools. No token signing, user login, actual PR,
external dispatch, or general-purpose authorization policy engine.
"""
from dataclasses import dataclass
import hashlib
import json
from uuid import uuid4

from persistent_runtime import RuntimeStore, LostLease


class Denied(PermissionError):
    pass


@dataclass(frozen=True)
class Principal:
    tenant: str
    user: str
    repo: str

    def __post_init__(self):
        if not all(isinstance(v, str) and v for v in self.key):
            raise ValueError("invalid principal")

    @property
    def key(self):
        return (self.tenant, self.user, self.repo)


ACTION = "publish_fixture"


def binding(principal, run_id, operation_id, args):
    if (not isinstance(args, dict) or set(args) != {"branch", "title"}
            or any(not isinstance(v, str) or not v or len(v.encode()) > 256
                   for v in args.values())):
        raise Denied("invalid arguments")
    # This only hashes validated simple strings and explicit scope, not all JSON.
    raw = json.dumps({"principal": principal.key, "run": run_id,
                      "operation": operation_id, "action": ACTION,
                      "schema": 1, "args": args}, sort_keys=True,
                     separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


class AuthorizationGate:
    def __init__(self, path, clock):
        self.store = RuntimeStore(path, clock)
        self.db = self.store.db
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS scope (
            run_id TEXT PRIMARY KEY, tenant TEXT NOT NULL,
            user TEXT NOT NULL, repo TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS policy (
            tenant TEXT, user TEXT, repo TEXT, action TEXT,
            generation INTEGER NOT NULL, enabled INTEGER NOT NULL,
            PRIMARY KEY(tenant,user,repo,action)
        );
        CREATE TABLE IF NOT EXISTS approval (
            run_id TEXT, operation_id TEXT, approval_id TEXT NOT NULL,
            binding TEXT NOT NULL, policy_generation INTEGER NOT NULL,
            expires REAL NOT NULL, consumed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(run_id,operation_id)
        );
        CREATE TABLE IF NOT EXISTS admission (
            run_id TEXT, operation_id TEXT, binding TEXT NOT NULL,
            state TEXT NOT NULL, epoch INTEGER NOT NULL,
            PRIMARY KEY(run_id,operation_id)
        );
        """)

    def close(self):
        self.store.close()

    def create_run(self, run_id, principal):
        with self.store.transaction():
            # Scope, Run and initial fact are committed together.
            self.db.execute("INSERT INTO scope VALUES (?,?,?,?)", (run_id, *principal.key))
            self.db.execute("INSERT INTO runs(id,state) VALUES (?,'queued')", (run_id,))
            self.store._event(run_id, "queued", 0)

    def set_policy(self, principal, enabled):
        # Authorized operator action. Every explicit mutation increases generation.
        with self.store.transaction():
            self.db.execute("""INSERT INTO policy VALUES (?,?,?,?,1,?)
                ON CONFLICT(tenant,user,repo,action) DO UPDATE SET
                generation=generation+1, enabled=excluded.enabled""",
                (*principal.key, ACTION, int(enabled)))

    def _policy(self, principal):
        row = self.db.execute("""SELECT generation,enabled FROM policy
            WHERE tenant=? AND user=? AND repo=? AND action=?""",
            (*principal.key, ACTION)).fetchone()
        if not row or not row[1]:
            raise Denied("policy disabled")
        return row[0]

    def _scope(self, run_id, principal):
        row = self.db.execute("""SELECT tenant,user,repo FROM scope
            WHERE run_id=?""", (run_id,)).fetchone()
        if row != principal.key:
            raise Denied("different scope")

    def approve(self, principal, run_id, operation_id, args, ttl):
        # Only a trusted user approval endpoint may invoke this method.
        if ttl <= 0:
            raise ValueError("positive expiry required")
        digest = binding(principal, run_id, operation_id, args)
        approval_id = uuid4().hex
        with self.store.transaction():
            self._scope(run_id, principal)
            generation = self._policy(principal)
            state = self.db.execute("SELECT state FROM runs WHERE id=?",
                                    (run_id,)).fetchone()
            if not state or state[0] not in ("queued", "running"):
                raise Denied("run not active")
            if self.db.execute("""SELECT 1 FROM admission
                    WHERE run_id=? AND operation_id=?""", (run_id, operation_id)).fetchone():
                raise Denied("already admitted; reconcile instead")
            self.db.execute("""INSERT INTO approval VALUES (?,?,?,?,?,?,0)
                ON CONFLICT(run_id,operation_id) DO UPDATE SET
                approval_id=excluded.approval_id, binding=excluded.binding,
                policy_generation=excluded.policy_generation,
                expires=excluded.expires, consumed=0""",
                (run_id, operation_id, approval_id, digest, generation, self.store.clock()+ttl))
        return approval_id

    def admit(self, principal, lease, operation_id, approval_id, args, fail=False):
        digest = binding(principal, lease.run_id, operation_id, args)
        with self.store.transaction():
            now = self.store.clock()
            self._scope(lease.run_id, principal)
            generation = self._policy(principal)
            try:
                self.store._owned(lease, now)
            except LostLease:
                raise Denied("invalid execution lease") from None
            changed = self.db.execute("""UPDATE approval SET consumed=1
                WHERE run_id=? AND operation_id=? AND approval_id=?
                AND binding=? AND policy_generation=? AND expires>? AND consumed=0""",
                (lease.run_id, operation_id, approval_id, digest, generation, now)).rowcount
            if changed != 1:
                raise Denied("no current matching approval")
            self.db.execute("INSERT INTO admission VALUES (?,?,?,'admitted',?)",
                            (lease.run_id, operation_id, digest, lease.epoch))
            if fail:
                raise RuntimeError("injected before commit")
            return "admitted"

    def cancel(self, run_id):
        # Trusted cancellation endpoint. Existing admission rows remain evidence.
        with self.store.transaction():
            row = self.db.execute("SELECT state,epoch FROM runs WHERE id=?",
                                  (run_id,)).fetchone()
            if row and row[0] in ("queued", "running"):
                self.db.execute("""UPDATE runs SET state='canceled',
                    worker=NULL,expiry=NULL WHERE id=?""", (run_id,))
                self.store._event(run_id, "canceled", row[1])

    def ledger(self, run_id):
        # Internal audit fixture, NOT an exposed cross-tenant read API.
        return self.db.execute("""SELECT operation_id,state,epoch FROM admission
            WHERE run_id=? ORDER BY operation_id""", (run_id,)).fetchall()
