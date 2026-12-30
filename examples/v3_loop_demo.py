"""One bounded teaching task, using the existing Harness and real local tests.

Only the fixed, synthetic project in a temporary directory is executable.
The model is scripted; it is not an evaluation of a language model.
"""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from minimal_harness import Call, Harness, HarnessError, Reply


BROKEN = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = """import unittest
from add import add

class AddTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
"""


def run_demo(max_steps=8):
    with tempfile.TemporaryDirectory(prefix="miniagent-r1-") as path:
        root = Path(path)
        source = root / "add.py"
        source.write_text(BROKEN, encoding="utf-8")
        (root / "test_add.py").write_text(TEST, encoding="utf-8")
        test_codes = []

        def test(_args):
            completed = subprocess.run(
                [sys.executable, "-B", "-m", "unittest", "test_add"],
                cwd=root, capture_output=True, text=True, timeout=10,
            )
            test_codes.append(completed.returncode)
            return {"exit_code": completed.returncode}

        def read(_args):
            return source.read_text(encoding="utf-8")

        def patch(args):
            source.write_text(args["source"], encoding="utf-8")
            return "patched"

        # Deliberately allow only the fixed synthetic patch, never arbitrary code.
        tools = {
            "test": (lambda a: a == {}, test),
            "read": (lambda a: a == {}, read),
            "patch": (lambda a: a == {"source": FIXED}, patch),
        }

        def scripted_model(messages):
            results = [m for m in messages if m["role"] == "tool"]
            if not results:
                return Reply(calls=(Call("test", {}, "c1"),))
            last = results[-1]
            if last["name"] == "test" and last["result"]["exit_code"] == 0:
                return Reply("tests passed; patch ready")
            if len(results) == 1 and last["name"] == "test" and last["result"]["exit_code"] == 1:
                return Reply(calls=(Call("read", {}, "c2"),))
            if last["name"] == "read" and last["result"] == BROKEN:
                return Reply(calls=(Call("patch", {"source": FIXED}, "c3"),))
            if last["name"] == "patch":
                return Reply(calls=(Call("test", {}, "c4"),))
            return Reply(stop="unexpected_result")

        harness = Harness(scripted_model, tools, max_steps=max_steps)
        try:
            final = harness.run("R1: repair the failing addition test")
        except HarnessError:
            final = None
        return {
            "run_id": "R1",
            "test_exit_codes": test_codes,
            "tools": [e["name"] for e in harness.events if e["kind"] == "tool_requested"],
            "patched": source.read_text(encoding="utf-8") == FIXED,
            "artifact_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "final": final,
            "terminal": harness.events[-1]["kind"],
        }


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
