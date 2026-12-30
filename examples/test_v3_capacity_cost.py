import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from metered_agent import MeteredStore, Profile
from v3_capacity_cost import schedule, summarize, usage_bounds


class CapacityTests(unittest.TestCase):
    def test_equal_load_different_arrival_shape(self):
        spread = schedule(list(range(0, 32, 4)), 4, 2)
        burst = schedule([0] * 8, 4, 2)
        a, b = summarize(spread, 2, 32, 8), summarize(burst, 2, 32, 8)
        self.assertEqual((a["p95_wait"], a["good"], a["occupied_slot_seconds"]), (0, 8, 32))
        self.assertEqual((b["p95_wait"], b["good"], b["occupied_slot_seconds"]), (12, 4, 32))
        self.assertEqual(a["reserved_slot_seconds"], b["reserved_slot_seconds"])
        self.assertEqual((a["idle_slot_seconds"], b["idle_slot_seconds"]), (32, 32))
        print("spread p95/good/occupied/reserved:", 0, 8, 32, 64)
        print("burst2 p95/good/occupied/reserved:", 12, 4, 32, 64)

    def test_capacity_tradeoff_at_same_window(self):
        burst = schedule([0] * 8, 4, 4)
        a = summarize(burst, 4, 32, 8)
        self.assertEqual((a["p95_wait"], a["good"], a["occupied_slot_seconds"],
                          a["reserved_slot_seconds"], a["idle_slot_seconds"]),
                         (4, 8, 32, 128, 96))
        print("burst4 p95/good/occupied/reserved:", 4, 8, 32, 128)

    def test_invalid_input_or_incomplete_window(self):
        for args in (([1, 0], 2, 1), ([0], 0, 1), ([0], 2, 0)):
            with self.assertRaises(ValueError):
                schedule(*args)
        with self.assertRaises(ValueError):
            summarize(schedule([0, 0], 4, 1), 1, 5, 8)
        self.assertEqual(summarize(schedule([], 4, 1), 1, 8, 8)["p95_wait"], None)

    def test_known_and_unknown_usage_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "metered.db"
            profile = Profile("http://127.0.0.1:12345/v1", "fixture", "fixture-account")
            with closing(MeteredStore(path, profile, lambda: 100)) as store:
                for label, usage in (("good", dict(prompt_tokens=3, completion_tokens=2, total_tokens=5)),
                                     ("unknown", None), ("pending", None)):
                    store.submit_task(label, label)
                    lease = store.claim("worker", 10)
                    req = store.reserve(lease)
                    if label == "pending":
                        continue
                    store.settle(req, "r1" if usage else None, usage)
                    if usage:
                        store.finish_task(lease, "synthetic verified marker")
                    else:
                        store.fail_task(lease)
                # Hypothetical 2/3 price units per token; explicit independent
                # fixture assumption of upper cost 20 per unresolved call.
                a = usage_bounds(path, 2, 3, unresolved_cap=20)
                self.assertEqual(a, {"known_units": 12, "unresolved_calls": 2, "upper_units": 52})
                self.assertEqual(usage_bounds(path, 2, 3)["upper_units"], None)
                print("reported known units/upper with assumed cap:", 12, 52)


if __name__ == "__main__":
    unittest.main()
