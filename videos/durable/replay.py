"""Pure projection for R7. No model, network or tool access during replay."""

from dataclasses import dataclass, replace
from functools import reduce


@dataclass(frozen=True)
class State:
    seq: int = 0
    run: str = ""
    plan: str = ""
    operation: str = ""
    receipt: str = ""


@dataclass(frozen=True)
class Event:
    seq: int
    kind: str
    value: str


LOG = (
    Event(1, "run", "R7"),
    Event(2, "plan", "普通快递"),
    Event(3, "operation", "#07"),
    Event(4, "receipt", "S42"),
)


def apply(state, event):
    if event.seq != state.seq + 1:
        raise ValueError("missing or repeated event")
    return replace(state, seq=event.seq, **{event.kind: event.value})


def replay(log, snapshot, version):
    # This tiny example retains the full stream for fallback.
    if version != 1 or snapshot.run != "R7" or not 0 < snapshot.seq <= len(log):
        snapshot = State()
    return reduce(apply, log[snapshot.seq :], snapshot)


def compare():
    full = reduce(apply, LOG, State())
    saved = reduce(apply, LOG[:2], State())
    restored = replay(LOG, saved, 1)
    assert full == restored
    assert restored.receipt == "S42"
    assert replay(LOG, saved, 2) == full
    partial = replay(LOG[:3], saved, 1)
    assert partial.operation and not partial.receipt
    return full, saved, restored


if __name__ == "__main__":
    for result in compare():
        print(result)
