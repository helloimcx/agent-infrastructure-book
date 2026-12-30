"""Deterministic demonstration of protocol-safe, bounded history projection.

Units are synthetic precomputed costs, not actual LLM tokens. The caller must
supply a single authorized branch/history plus mandatory constraints. No
summarization, model invocation, memory retrieval, or operation recovery.
"""
import json
from dataclasses import dataclass


class ProjectionError(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    id: str
    role: str
    units: int
    calls: tuple = ()
    result_for: str = ""
    required: bool = False


@dataclass(frozen=True)
class Projection:
    kept: tuple
    omitted: tuple
    units: int


def groups(events):
    """Group an assistant tool request with all its immediately following results."""
    seen_events = set()
    seen_calls = set()
    for e in events:
        if not e.id or e.id in seen_events:
            raise ProjectionError("duplicate event ID")
        seen_events.add(e.id)
        if type(e.units) is not int or e.units < 0:
            raise ProjectionError("invalid units")
        if e.role not in ("user", "system", "assistant", "tool"):
            raise ProjectionError("invalid role")
        if (e.role != "assistant" and e.calls) or (e.role != "tool" and e.result_for):
            raise ProjectionError("invalid role fields")
    i = 0
    while i < len(events):
        request = events[i]
        if request.role == "tool":
            raise ProjectionError("orphan tool result")
        if not request.calls:
            yield (request,)
            i += 1
            continue

        waiting = set(request.calls)
        if "" in waiting or len(waiting) != len(request.calls) or waiting & seen_calls:
            raise ProjectionError("duplicate or invalid call ID")
        seen_calls.update(waiting)
        batch = [request]
        i += 1
        while waiting:
            if i == len(events) or events[i].role != "tool":
                raise ProjectionError("incomplete tool batch")
            result = events[i]
            if result.result_for not in waiting:
                raise ProjectionError("unexpected or duplicate result")
            waiting.remove(result.result_for)
            batch.append(result)
            i += 1
        yield tuple(batch)


def project(events, budget):
    if type(budget) is not int or budget < 0:
        raise ProjectionError("invalid budget")
    batches = list(groups(tuple(events)))
    costs = [sum(e.units for e in batch) for batch in batches]
    selected = {i for i, batch in enumerate(batches) if any(e.required for e in batch)}
    consumed = sum(costs[i] for i in selected)
    if consumed > budget:
        raise ProjectionError("mandatory context exceeds budget")
    # Newest complete optional group first; skip whole groups that do not fit.
    for i in range(len(batches) - 1, -1, -1):
        if i not in selected and consumed + costs[i] <= budget:
            selected.add(i)
            consumed += costs[i]
    kept = tuple(e.id for i, batch in enumerate(batches) if i in selected for e in batch)
    omitted = tuple(e.id for i, batch in enumerate(batches) if i not in selected for e in batch)
    return Projection(kept, omitted, consumed)


if __name__ == "__main__":
    demo = [
        Event("goal", "user", 3, required=True),
        Event("a1", "assistant", 2, calls=("c1", "c2")),
        Event("t1", "tool", 4, result_for="c1"),
        Event("t2", "tool", 4, result_for="c2"),
        Event("note", "assistant", 3),
        Event("latest", "user", 2, required=True),
    ]
    print(json.dumps(project(demo, 8).__dict__))
