import unittest
from v3_replay_client import ReplayClient, Event, Gap, NeedSnapshot


class ReplayTests(unittest.TestCase):
    def test_gap_does_not_advance_contiguous_cursor(self):
        c = ReplayClient("R1", 40)
        with self.assertRaises(Gap):
            c.apply(Event("R1", 46, "succeeded"))
        self.assertEqual(c.cursor, 40)
        for seq in range(41, 46):
            c.apply(Event("R1", seq, "progress"))
        c.apply(Event("R1", 46, "succeeded"))
        self.assertEqual(c.cursor, 46)
        self.assertFalse(c.apply(Event("R1", 46, "succeeded")))
        self.assertEqual(c.applied, [41, 42, 43, 44, 45, 46])

    def test_other_run_never_advances_cursor(self):
        c = ReplayClient("R1", 0)
        with self.assertRaises(ValueError):
            c.apply(Event("R2", 1, "queued"))
        self.assertEqual(c.cursor, 0)

    def test_retention_gap_requires_snapshot(self):
        c = ReplayClient("R1", 40)
        with self.assertRaises(NeedSnapshot):
            c.check_retention(oldest=45, newest=50)
        c.check_retention(oldest=41, newest=50)  # exactly at retained boundary
        c.install_snapshot("R1", 50)
        c.apply(Event("R1", 51, "progress"))
        self.assertEqual(c.cursor, 51)
        self.assertEqual(c.applied, [51])

    def test_snapshot_cannot_move_cursor_back_or_to_other_run(self):
        c = ReplayClient("R1", 40)
        for run, seq in [("R1", 39), ("R2", 50)]:
            with self.assertRaises(ValueError):
                c.install_snapshot(run, seq)
        self.assertEqual(c.cursor, 40)
