"""A contiguous-cursor teaching consumer, not an HTTP protocol implementation.

Apply only already-authorized, immutable, dense Run events. Ignore duplicates;
a gap triggers catch-up instead of buffering out-of-order payloads. The example
records applied sequence numbers, not a persistent UI projection.
"""
from dataclasses import dataclass
import json


class Gap(ValueError):
    pass


class NeedSnapshot(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    run_id: str
    seq: int
    kind: str


class ReplayClient:
    def __init__(self, run_id, cursor=0):
        if type(cursor) is not int or cursor < 0:
            raise ValueError("invalid cursor")
        self.run_id = run_id
        self.cursor = cursor
        self.applied = []

    def apply(self, event):
        if event.run_id != self.run_id or type(event.seq) is not int or event.seq < 1:
            raise ValueError("invalid event stream")
        if event.seq <= self.cursor:
            return False
        if event.seq != self.cursor + 1:
            raise Gap("catch up from last contiguous cursor")
        self.applied.append(event.seq)
        self.cursor = event.seq
        return True

    def check_retention(self, oldest, newest):
        if (type(oldest) is not int or type(newest) is not int or newest < 0
                or not 1 <= oldest <= newest + 1 or self.cursor > newest):
            raise ValueError("invalid retention bounds")
        if self.cursor + 1 < oldest:
            raise NeedSnapshot("cursor is outside retained history")

    def install_snapshot(self, run_id, seq):
        if run_id != self.run_id or type(seq) is not int or seq < self.cursor:
            raise ValueError("invalid snapshot")
        self.cursor = seq
        self.applied.clear()


def run_demo():
    c = ReplayClient("R1", 40)
    try:
        c.apply(Event("R1", 46, "succeeded"))
    except Gap:
        after_gap = c.cursor
    # Authoritative catch-up, including the previously observed event.
    for seq in range(41, 47):
        c.apply(Event("R1", seq, "succeeded" if seq == 46 else "progress"))
    duplicate_applied = c.apply(Event("R1", 46, "succeeded"))
    return {"cursor_after_gap": after_gap, "replayed": c.applied,
            "final_cursor": c.cursor, "duplicate_applied": duplicate_applied}


if __name__ == "__main__":
    print(json.dumps(run_demo()))
