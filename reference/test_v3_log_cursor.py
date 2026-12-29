"""Byte offsets, replays and exit/output independence; synthetic frames."""
import unittest

from v3_log_cursor import OutputCursor


class CursorTests(unittest.TestCase):
    def test_gap_replay_and_utf8_split(self):
        text = "A修复\n"
        data = text.encode()
        cursor = OutputCursor()
        self.assertEqual(cursor.accept(0, data[:2]), "advanced")
        self.assertEqual(cursor.offset, 2)
        self.assertEqual(cursor.accept(4, data[4:]), "need_replay")
        self.assertEqual(cursor.offset, 2)
        cursor.finish(len(data))
        self.assertFalse(cursor.complete)
        self.assertEqual(cursor.accept(0, data[:4]), "advanced")
        self.assertEqual(cursor.accept(2, data[2:4]), "duplicate")
        self.assertEqual(cursor.accept(4, data[4:]), "advanced")
        self.assertTrue(cursor.complete)
        self.assertEqual(bytes(cursor.data).decode(), text)

    def test_conflict_limit_and_terminal_contract(self):
        cursor = OutputCursor(limit=4)
        cursor.accept(0, b"AB")
        with self.assertRaises(ValueError):
            cursor.accept(1, b"XC")
        self.assertEqual(cursor.offset, 2)
        with self.assertRaises(ValueError):
            cursor.finish(1)
        with self.assertRaises(ValueError):
            cursor.finish(5)
        cursor.finish(3)
        with self.assertRaises(ValueError):
            cursor.accept(2, b"CD")
        cursor.accept(2, b"C")
        with self.assertRaises(ValueError):
            cursor.finish(4)
        self.assertTrue(cursor.complete)
