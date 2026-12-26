"""Regression checks for the lesson's two paths and its published timestamps."""

from dataclasses import replace
from functools import reduce
from pathlib import Path
import re
import unittest

from replay import State, LOG, apply, replay

ROOT = Path(__file__).resolve().parents[2]


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = reduce(apply, LOG[:2], State())
        self.expected = State(4, "R7", "普通快递", "#07", "S42")

    def test_both_paths(self):
        self.assertEqual(reduce(apply, LOG, State()), self.expected)
        self.assertEqual(replay(LOG, self.snapshot, 1), self.expected)

    def test_no_receipt(self):
        pending = replay(LOG[:3], self.snapshot, 1)
        self.assertEqual(pending.operation, "#07")
        self.assertEqual(pending.receipt, "")

    def test_reject_missing_or_duplicate(self):
        for e in (LOG[1], LOG[3]):
            with self.assertRaises(ValueError):
                apply(self.snapshot, e)

    def test_invalid_snapshot_falls_back(self):
        bad = replace(self.snapshot, plan="加急")
        for snap, version in [
            (bad, 2),
            (replace(bad, run="other"), 1),
            (replace(bad, seq=-1), 1),
            (replace(bad, seq=5), 1),
        ]:
            self.assertEqual(replay(LOG, snap, version), self.expected)

    def test_web_player_and_captions(self):
        page = (
            ROOT / "docs/handbook/03-agent-runtime/durable-execution.md"
        ).read_text()
        buttons = [float(x) for x in re.findall(r"\[([\d.]+), '\d\d:\d\d'", page)]
        self.assertEqual(len(buttons), 8)

        def times(suffix):
            content = (
                ROOT / f"docs/public/videos/durable-execution.{suffix}vtt"
            ).read_text()
            return [
                (int(m) * 60 + float(s))
                for m, s in re.findall(r"00:(\d\d):(\d\d\.\d{3})", content)
            ]

        chapters = times("chapters.")
        self.assertEqual([round(x, 3) for x in chapters[::2]], buttons)
        frames = list(
            map(int, Path(__file__).with_name("frames.txt").read_text().split())
        )
        captions = times("")
        self.assertEqual(len(captions), len(frames) * 2)
        for i in range(len(frames)):
            self.assertAlmostEqual(captions[2 * i], sum(frames[:i]) / 24, delta=0.00051)
            self.assertAlmostEqual(
                captions[2 * i + 1], sum(frames[: i + 1]) / 24, delta=0.00051
            )
        self.assertEqual(chapters[-1], captions[-1])
