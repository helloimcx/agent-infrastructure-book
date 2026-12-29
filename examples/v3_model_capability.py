"""Local reservation + one-use admission + synthetic HTTP provider exercise.

The Lease argument stands for a claim bound to an already-authenticated
workload at a trusted endpoint; no login/tenant/HTTP broker is implemented.
Only a trusted broker process may open this SQLite database. First-model
goal only, no actual checkpoint history, streaming, or billing service.
"""
import hashlib
import secrets
from metered_agent import MeteredStore
from model_adapter import ChatAdapter, NoRedirect
from urllib.request import build_opener, ProxyHandler
from persistent_runtime import Lease, LostLease


class Denied(PermissionError):
    pass


class Injected(RuntimeError):
    pass


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Broker:
    def __init__(self, path, profile, synthetic_key, clock):
        # Constrain this exercise to an explicit loopback provider fixture.
        if not profile.base_url.startswith("http://127.0.0.1:"):
            raise ValueError("loopback fixture required")
        self.adapter = ChatAdapter(profile.base_url, synthetic_key, profile.model,
                                   profile.timeout)
        self.adapter.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.store = MeteredStore(path, profile, clock)
        self.db = self.store.db
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS broker_policy (
            id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER, enabled INTEGER
        );
        INSERT OR IGNORE INTO broker_policy VALUES (1,1,1);
        CREATE TABLE IF NOT EXISTS capabilities (
            request_id TEXT PRIMARY KEY, run_id TEXT, worker TEXT, epoch INTEGER,
            profile_version TEXT, generation INTEGER, goal_digest TEXT,
            token_digest TEXT UNIQUE, expires REAL, state TEXT
        );
        """)

    def close(self):
        self.store.close()

    def set_policy(self, enabled):
        # Trusted admin API, not callable by the untrusted worker.
        with self.store.transaction():
            self.db.execute("""UPDATE broker_policy SET generation=generation+1,
                enabled=? WHERE id=1""", (int(enabled),))

    def _generation(self):
        generation, enabled = self.db.execute(
            "SELECT generation,enabled FROM broker_policy WHERE id=1").fetchone()
        if not enabled:
            raise Denied("policy disabled")
        return generation

    def _reserved(self, lease, req):
        try:
            self.store._owned(lease, self.store.clock())
        except LostLease:
            raise Denied("lease not current") from None
        row = self.db.execute("""SELECT q.goal FROM model_usage u
            JOIN requests q ON q.run_id=u.run_id
            WHERE u.request_id=? AND u.run_id=? AND u.epoch=?
            AND u.state='pending' AND u.profile_version=?""",
            (req, lease.run_id, lease.epoch, self.store.profile.version)).fetchone()
        if not row:
            raise Denied("no matching reservation")
        return row[0]

    def grant(self, lease, req, ttl=10):
        if type(ttl) is not int or not 1 <= ttl <= 60:
            raise ValueError("invalid TTL")
        cap = secrets.token_urlsafe(32)
        with self.store.transaction():
            generation = self._generation()
            goal = self._reserved(lease, req)
            inserted = self.db.execute("""INSERT INTO capabilities
                VALUES (?,?,?,?,?,?,?,?,?,'issued')
                ON CONFLICT(request_id) DO NOTHING""",
                (req, lease.run_id, lease.worker, lease.epoch,
                 self.store.profile.version, generation, digest(goal), digest(cap),
                 self.store.clock()+ttl)).rowcount
            if not inserted:
                raise Denied("grant already exists")
        return cap

    def redeem(self, lease, cap, fail_at=None):
        if not isinstance(cap, str) or len(cap) != 43:
            raise Denied("invalid capability")
        with self.store.transaction():
            generation = self._generation()
            row = self.db.execute("""SELECT request_id,run_id,worker,epoch,goal_digest
                FROM capabilities WHERE token_digest=? AND generation=?
                AND profile_version=? AND state='issued' AND expires>?""",
                (digest(cap), generation, self.store.profile.version,
                 self.store.clock())).fetchone()
            if not row or Lease(*row[1:4]) != lease:
                raise Denied("no matching capability")
            req = row[0]
            goal = self._reserved(lease, req)
            if digest(goal) != row[4]:
                raise Denied("authoritative input changed")
            self.db.execute("UPDATE capabilities SET state='consumed' WHERE request_id=?",
                            (req,))
            if fail_at == "before_commit":
                raise Injected("before consume commit")
        # At most one local admission. Network effect is outside the transaction.
        if fail_at == "after_consume":
            raise Injected("after consume commit, before provider call")
        observation = []
        try:
            reply = self.adapter([{"role": "user", "text": goal}],
                                 lambda *args: observation.append(args))
        except Exception:
            self._finish(req, "unusable", observation)
            raise
        if fail_at == "after_response":
            raise Injected("after provider response, before local settlement")
        self._finish(req, "returned", observation)
        return reply

    def _finish(self, req, state, observation):
        # Usage and capability completion are intentionally separate writes;
        # known usage is never erased, and consumed capability cannot replay.
        self.store.settle(req, *(observation[0] if observation else (None, None)))
        with self.store.transaction():
            changed = self.db.execute("""UPDATE capabilities SET state=?
                WHERE request_id=? AND state='consumed'""", (state, req)).rowcount
            if changed != 1:
                raise RuntimeError("invalid completion")

    def state(self, req):
        return self.db.execute("""SELECT c.state,u.state FROM capabilities c
            JOIN model_usage u ON u.request_id=c.request_id WHERE c.request_id=?""",
            (req,)).fetchone()
