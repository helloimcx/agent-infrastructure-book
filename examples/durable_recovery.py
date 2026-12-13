"""Teaching model: separate durable intent and idempotent downstream effect."""
import sqlite3
import hashlib

class SimulatedCrash(RuntimeError):
    pass

class NeedsReconciliation(RuntimeError):
    pass

class Ledger:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS ops (id TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL, result TEXT)")
        self.db.commit()

    def close(self):
        self.db.close()

    def run(self, key, payload, downstream, *, retry_safe, crash=False):
        digest = hashlib.sha256(payload.encode()).hexdigest()
        row = self.db.execute("SELECT digest,status,result FROM ops WHERE id=?", (key,)).fetchone()
        if row:
            if row[0] != digest:
                raise ValueError("operation key reused with different parameters")
            if row[1] == "completed":
                return row[2]
            if not retry_safe:
                raise NeedsReconciliation(key)
        else:
            with self.db:
                self.db.execute("INSERT INTO ops VALUES (?,?,'pending',NULL)", (key,digest))
        result = downstream(key, payload)
        if crash:
            raise SimulatedCrash("effect happened before local result commit")
        with self.db:
            self.db.execute("UPDATE ops SET status='completed',result=? WHERE id=?", (result,key))
        return result

class IdempotentService:
    def __init__(self):
        self.effects = {}
        self.calls = 0
    def __call__(self, key, payload):
        self.calls += 1
        if key not in self.effects:
            self.effects[key] = "accepted:" + payload
        return self.effects[key]
