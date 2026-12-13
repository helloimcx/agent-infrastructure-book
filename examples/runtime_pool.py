from dataclasses import dataclass
from threading import Lock

@dataclass(frozen=True)
class Lease:
    session: str
    owner: str
    token: int
    expires: float

class Pool:
    """In-memory educational lease store, not a distributed runtime."""
    def __init__(self):
        self._leases = {}
        self._state = {}
        self._lock = Lock()

    def acquire(self, session, owner, now, ttl):
        if ttl <= 0:
            raise ValueError('ttl must be positive')
        with self._lock:
            old = self._leases.get(session)
            if old and old.expires > now:
                return None
            lease = Lease(session, owner, old.token + 1 if old else 1, now + ttl)
            self._leases[session] = lease
            return lease

    def commit(self, lease, value, now):
        with self._lock:
            current = self._leases.get(lease.session)
            if current != lease or now >= lease.expires:
                return False
            self._state[lease.session] = value
            return True

    def read(self, session):
        with self._lock:
            return self._state.get(session)
