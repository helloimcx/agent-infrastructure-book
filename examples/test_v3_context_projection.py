import unittest
from v3_context_projection import Event, ProjectionError, project


class ProjectionTests(unittest.TestCase):
    def history(self):
        return [
            Event("goal", "user", 3, required=True),
            Event("a1", "assistant", 2, calls=("c1", "c2")),
            Event("t1", "tool", 4, result_for="c1"),
            Event("t2", "tool", 4, result_for="c2"),
            Event("note", "assistant", 3),
            Event("latest", "user", 2, required=True),
        ]

    def test_atomic_batch_omission(self):
        p = project(self.history(), 8)
        self.assertEqual(p.kept, ("goal", "note", "latest"))
        self.assertEqual(p.omitted, ("a1", "t1", "t2"))
        self.assertEqual(p.units, 8)

    def test_whole_batch_kept_in_original_order(self):
        p = project(self.history(), 18)
        self.assertEqual(p.kept, tuple(e.id for e in self.history()))
        self.assertEqual(p.omitted, ())

    def test_incomplete_batch_is_not_projected(self):
        with self.assertRaisesRegex(ProjectionError, "incomplete"):
            project(self.history()[:3], 100)

    def test_mandatory_context_cannot_be_silently_truncated(self):
        with self.assertRaisesRegex(ProjectionError, "mandatory"):
            project(self.history(), 4)

    def test_orphan_and_duplicate_tool_ids_rejected(self):
        with self.assertRaisesRegex(ProjectionError, "orphan"):
            project([Event("orphan", "tool", 1, result_for="c1")], 4)
        h = self.history()
        h[3] = Event("t2", "tool", 4, result_for="c1")
        with self.assertRaises(ProjectionError):
            project(h, 100)

    def test_required_result_pins_entire_batch(self):
        events = self.history()
        events[2] = Event("t1", "tool", 4, result_for="c1", required=True)
        with self.assertRaisesRegex(ProjectionError, "mandatory"):
            project(events, 14)
        self.assertEqual(project(events, 15).kept, ("goal", "a1", "t1", "t2", "latest"))
