"""Two independently seeded teaching fixtures, not a production memory service.

Use immutable, trusted Run events; memory writes represent already validated
candidates. SQLite tables model an authoritative store and independent search
index, with a synchronous authorization/revision check before returning facts.
No actual embeddings, ACL service, physical erasure, or broker is implemented.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import sqlite3


class Gap(ValueError):
    pass


class Conflict(ValueError):
    pass


class Database:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5)

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def close(self):
        self.db.close()


class RunProjection(Database):
    def __init__(self, path):
        super().__init__(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS view (
            run_id TEXT PRIMARY KEY, cursor INTEGER NOT NULL, state TEXT)""")

    def get(self, run_id):
        return self.db.execute("SELECT cursor,state FROM view WHERE run_id=?",
                               (run_id,)).fetchone() or (0, None)

    def apply(self, run_id, event, fail=False):
        seq, kind, _epoch = event
        if type(seq) is not int or seq < 1:
            raise ValueError("invalid event seq")
        with self.transaction():
            cursor, state = self.get(run_id)
            if seq <= cursor:
                return False
            if seq != cursor + 1:
                raise Gap("catch up from the contiguous cursor")
            state = {"queued": "queued", "claimed": "running",
                     "succeeded": "succeeded"}.get(kind, state)
            self.db.execute("""INSERT INTO view VALUES (?,?,?)
                ON CONFLICT(run_id) DO UPDATE SET cursor=excluded.cursor,
                state=excluded.state""", (run_id, seq, state))
            if fail:
                raise RuntimeError("injected before commit")
            return True


@dataclass(frozen=True)
class Memory:
    tenant: str
    scope: str
    memory_id: str
    version: int
    content: str | None
    source: str | None

    @property
    def key(self):
        return (self.tenant, self.scope, self.memory_id)

    @property
    def row(self):
        return (*self.key, self.version, self.content, self.source)


class MemoryRows(Database):
    def __init__(self, path):
        super().__init__(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS memory (
            tenant TEXT, scope TEXT, memory_id TEXT, version INTEGER NOT NULL,
            content TEXT, source TEXT, PRIMARY KEY(tenant,scope,memory_id))""")

    def current(self, tenant, scope, memory_id):
        row = self.db.execute("""SELECT * FROM memory
            WHERE tenant=? AND scope=? AND memory_id=?""",
            (tenant, scope, memory_id)).fetchone()
        return Memory(*row) if row else None

    def _write(self, item):
        self.db.execute("""INSERT INTO memory VALUES (?,?,?,?,?,?)
            ON CONFLICT(tenant,scope,memory_id) DO UPDATE SET
            version=excluded.version, content=excluded.content, source=excluded.source""",
            item.row)


class MemoryAuthority(MemoryRows):
    def __init__(self, path):
        super().__init__(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS changes (
            tenant TEXT, scope TEXT, memory_id TEXT, version INTEGER NOT NULL,
            content TEXT, source TEXT, PRIMARY KEY(tenant,scope,memory_id,version))""")

    def publish(self, tenant, scope, memory_id, expected, content, source, fail=False):
        with self.transaction():
            return self._publish_in_transaction(tenant, scope, memory_id, expected,
                                                content, source, fail)

    def _publish_in_transaction(self, tenant, scope, memory_id, expected,
                                content, source, fail=False):
        # Used by the Dreaming gate so source checks and publish share one lock.
        if not self.db.in_transaction:
            raise RuntimeError("publish requires a transaction")
        if not all((tenant, scope, memory_id)):
            raise ValueError("identity required")
        if (content is None) != (source is None):
            raise ValueError("live record requires source; tombstone has neither")
        old = self.current(tenant, scope, memory_id)
        version = old.version if old else 0
        if expected != version:
            raise Conflict("stale candidate")
        new = Memory(tenant, scope, memory_id, version + 1, content, source)
        self._write(new)
        self.db.execute("INSERT INTO changes VALUES (?,?,?,?,?,?)", new.row)
        if fail:
            raise RuntimeError("injected before commit")
        return new

    def changes(self):
        return [Memory(*r) for r in self.db.execute(
            "SELECT * FROM changes ORDER BY tenant,scope,memory_id,version")]


class MemoryIndex(MemoryRows):
    def version(self, tenant, scope, memory_id):
        item = self.current(tenant, scope, memory_id)
        return item.version if item else 0

    def apply(self, item):
        # Consume only trusted, complete authority revisions; not user messages.
        with self.transaction():
            old = self.current(*item.key)
            if old and item.version < old.version:
                return False
            if old and item.version == old.version:
                if item != old:
                    raise Conflict("same version, different revision")
                return False
            self._write(item)
            return True

    def retrieve(self, authority, tenant, scope, query):
        # Caller has already resolved authorized tenant/scope on the server.
        # Index is a candidate generator, never the response payload authority.
        candidates = self.db.execute("""SELECT memory_id,version FROM memory
            WHERE tenant=? AND scope=? AND instr(content,?)>0
            ORDER BY memory_id""", (tenant, scope, query)).fetchall()
        result = []
        for memory_id, version in candidates:
            item = authority.current(tenant, scope, memory_id)
            if item and item.version == version and item.content is not None:
                result.append(item)
        return result
