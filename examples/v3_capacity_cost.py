"""Finite integer-time FCFS model and hypothetical usage arithmetic.

This is not a real load generator, scheduler, provider price or billing service.
"""
import heapq
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Job:
    arrival: int
    start: int
    end: int
    slot: int


def schedule(arrivals, duration, slots):
    if (type(duration) is not int or duration <= 0 or
            type(slots) is not int or slots <= 0):
        raise ValueError("positive integer duration and slots required")
    if (any(type(a) is not int or a < 0 for a in arrivals) or
            list(arrivals) != sorted(arrivals)):
        raise ValueError("sorted nonnegative integer arrivals required")
    available = [(0, slot) for slot in range(slots)]
    heapq.heapify(available)
    jobs = []
    for arrival in arrivals:
        free, slot = heapq.heappop(available)
        start = max(arrival, free)
        end = start + duration
        jobs.append(Job(arrival, start, end, slot))
        heapq.heappush(available, (end, slot))
    return jobs


def summarize(jobs, slots, window, deadline):
    if any(type(v) is not int or v <= 0 for v in (slots, window, deadline)):
        raise ValueError("positive integer parameters required")
    # Only summarize fully drained fixtures over the same reservation window.
    last = dict.fromkeys(range(slots), 0)
    for job in jobs:
        if (job.slot not in last or not 0 <= job.arrival <= job.start < job.end <= window
                or job.start < last[job.slot]):
            raise ValueError("invalid schedule or unfinished window")
        last[job.slot] = job.end
    waits = sorted(j.start-j.arrival for j in jobs)
    occupied = sum(j.end-j.start for j in jobs)
    return {"p95_wait": waits[(95*len(waits)+99)//100-1] if waits else None,
            "good": sum(j.end-j.arrival <= deadline for j in jobs),
            "occupied_slot_seconds": occupied,
            "reserved_slot_seconds": slots*window,
            "idle_slot_seconds": slots*window-occupied}


def usage_bounds(path, input_price, output_price, unresolved_cap=None):
    """Hypothetical price per reported token; cap is an external assumption."""
    if any(type(v) is not int or v < 0 for v in (input_price, output_price)):
        raise ValueError("nonnegative integer prices required")
    if unresolved_cap is not None and (type(unresolved_cap) is not int or unresolved_cap < 0):
        raise ValueError("invalid assumed cap")
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT mode FROM agent_store_mode WHERE id=1").fetchone() != ("metered-chat-v1",):
            raise ValueError("not a metered fixture")
        known = unresolved = 0
        for state, inp, out, n in db.execute(
                "SELECT state,prompt_tokens,completion_tokens,total_tokens FROM model_usage"):
            if state in ("pending", "unknown"):
                unresolved += 1
            elif (state == "known" and type(inp) is int and inp >= 0 and
                  type(out) is int and out >= 0 and inp+out == n):
                known += inp*input_price + out*output_price
            else:
                raise ValueError("inconsistent usage observation")
        db.commit()
    upper = (known if not unresolved else None if unresolved_cap is None
             else known + unresolved*unresolved_cap)
    return {"known_units": known, "unresolved_calls": unresolved, "upper_units": upper}
