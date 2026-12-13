import unittest
from minimal_harness import Harness, HarnessError, Reply, Call

class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.effects = []
        self.tools = {"write": (lambda a: isinstance(a, dict) and set(a) == {"text"} and isinstance(a["text"], str), self.write)}

    def write(self, a):
        self.effects.append(a["text"])
        return "saved"

    def scripted(self, *replies):
        iterator = iter(replies)
        return lambda messages: next(iterator)

    def test_two_turns(self):
        h = Harness(self.scripted(Reply(calls=(Call("write", {"text": "patch"}),)), Reply("done")), self.tools)
        self.assertEqual(h.run("fix"), "done")
        self.assertEqual(self.effects, ["patch"])
        self.assertEqual([x["kind"] for x in h.events], ["run_started", "model_completed", "tool_requested", "tool_completed", "model_completed", "run_completed"])

    def test_truncated_never_executes(self):
        h = Harness(self.scripted(Reply(calls=(Call("write", {"text": "partial"}),), stop="length")), self.tools)
        with self.assertRaises(HarnessError):
            h.run("fix")
        self.assertEqual(self.effects, [])

    def test_invalid_batch_has_no_effect(self):
        h = Harness(self.scripted(Reply(calls=(Call("write", {"text": "ok"}), Call("missing", {})))), self.tools)
        with self.assertRaises(HarnessError):
            h.run("fix")
        self.assertEqual(self.effects, [])

    def test_step_budget(self):
        h = Harness(lambda m: Reply(calls=(Call("write", {"text": "x"}),)), self.tools, max_steps=1)
        with self.assertRaises(HarnessError):
            h.run("fix")
        self.assertEqual(self.effects, ["x"])
        self.assertEqual(h.events[-1]["reason"], "step_budget")

    def test_tool_exception(self):
        def fail(a):
            raise OSError("simulated")
        h = Harness(self.scripted(Reply(calls=(Call("write", {"text": "x"}),))), {"write": (lambda a: True, fail)})
        with self.assertRaises(HarnessError):
            h.run("fix")
        self.assertEqual(h.events[-1]["reason"], "tool_error")
