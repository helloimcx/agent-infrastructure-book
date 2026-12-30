"""Only synthetic neighbouring directories; no host/user files."""
import tempfile
import unittest
from pathlib import Path

from v3_workspace_path import read_small, demonstrate


class PathTests(unittest.TestCase):
    def test_link_escape_and_rejected_components(self):
        result = demonstrate()
        self.assertEqual(result, {
            "lexical_prefix": True, "ordinary_read": "neighbor-fixture",
            "safe_read": "workspace-fixture", "ancestor_link_refused": True,
            "leaf_link_refused": True,
        })

    def test_bounded_regular_file_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "large").write_bytes(b"abcd")
            (root / "dir").mkdir()
            for path in ("../large", "/large", "dir/../large", "dir//file", "dir"):
                with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
                    read_small(root, path, 3)
            with self.assertRaises(ValueError):
                read_small(root, "large", 3)
            self.assertEqual(read_small(root, "large", 4), b"abcd")
