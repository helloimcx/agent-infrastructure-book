"""Synthetic provider only: no environment credentials or live model calls."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from metered_agent import Profile, MeteredStore, BudgetExceeded
from v3_model_capability import Broker, Denied, Injected, digest


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.db"
        self.now = 100
        self.requests = []
        self.key = "synthetic-provider-key-never-live"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.headers.get("Authorization"), self.path, body))
                payload = json.dumps({"id": "r1", "choices": [{
                    "finish_reason": "stop", "message": {
                        "role": "assistant", "content": "fixture ok"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2,
                              "total_tokens": 5}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.profile = Profile(f"http://127.0.0.1:{server.server_port}/v1",
                               "test-model", "synthetic-account", 2, 100)
        self.store = MeteredStore(self.path, self.profile, lambda: self.now)
        self.addCleanup(self.store.close)
        self.rid, _ = self.store.submit_task("fixture", "one two")
        self.lease = self.store.claim("worker-a", 30)
        self.req = self.store.reserve(self.lease)
        self.broker = self.open()
        self.addCleanup(self.broker.close)

    def open(self):
        return Broker(self.path, self.profile, self.key, lambda: self.now)

    def test_authority_and_single_use(self):
        wrong = replace(self.lease, worker="worker-b")
        with self.assertRaises(Denied):
            self.broker.grant(wrong, self.req)
        with self.assertRaises(Denied):
            self.broker.grant(self.lease, "different-request")
        cap = self.broker.grant(self.lease, self.req)
        self.assertEqual(self.broker.db.execute(
            "SELECT token_digest FROM capabilities").fetchone(), (digest(cap),))
        with self.assertRaises(Denied):
            self.broker.grant(self.lease, self.req)
        with self.assertRaises(Denied):
            self.broker.redeem(wrong, cap)
        reply = self.broker.redeem(self.lease, cap)
        self.assertEqual(reply.text, "fixture ok")
        with self.assertRaises(Denied):
            self.broker.redeem(self.lease, cap)
        self.assertEqual(self.broker.state(self.req), ("returned", "known"))
        self.assertEqual(self.store.summary(self.rid)["reported_total_tokens"], 5)
        self.assertEqual(len(self.requests), 1)
        auth, path, body = self.requests[0]
        self.assertEqual((auth, path, body["model"], body["messages"][-1]["content"]),
                         ("Bearer " + self.key, "/v1/chat/completions", "test-model", "one two"))
        self.assertNotIn(self.key.encode(), self.path.read_bytes())
        self.assertNotIn(cap.encode(), self.path.read_bytes())

    def test_competing_redeemers(self):
        cap = self.broker.grant(self.lease, self.req)

        def attempt(_):
            with closing(self.open()) as broker:
                try:
                    broker.redeem(self.lease, cap)
                    return "returned"
                except Denied:
                    return "denied"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(2))), ["denied", "returned"])
        self.assertEqual(len(self.requests), 1)

    def test_expiry(self):
        cap = self.broker.grant(self.lease, self.req, ttl=5)
        self.now = 105
        with self.assertRaises(Denied):
            self.broker.redeem(self.lease, cap)
        self.assertEqual(self.requests, [])

    def test_generation_does_not_revive_capability(self):
        cap = self.broker.grant(self.lease, self.req)
        self.broker.set_policy(False)
        self.broker.set_policy(True)
        with self.assertRaises(Denied):
            self.broker.redeem(self.lease, cap)
        self.assertEqual(self.requests, [])

    def test_takeover_fences_old_grant(self):
        cap = self.broker.grant(self.lease, self.req)
        self.now = 130
        new = self.store.claim("worker-b", 30)
        self.assertEqual(new.epoch, 2)
        for claimant in (self.lease, new):
            with self.assertRaises(Denied):
                self.broker.redeem(claimant, cap)
        with self.assertRaises(BudgetExceeded):
            self.store.reserve(new)
        self.assertEqual(self.requests, [])

    def test_authoritative_input_change(self):
        cap = self.broker.grant(self.lease, self.req)
        # Simulate a trusted writer changing the input after grant.
        with self.store.transaction():
            self.store.db.execute("UPDATE requests SET goal=? WHERE run_id=?",
                                  ("changed", self.rid))
        with self.assertRaises(Denied):
            self.broker.redeem(self.lease, cap)
        self.assertEqual(self.requests, [])

    def test_cancel(self):
        cap = self.broker.grant(self.lease, self.req)
        self.store.cancel(self.rid)
        with self.assertRaises(Denied):
            self.broker.redeem(self.lease, cap)
        self.assertEqual(self.requests, [])

    def test_rollback_before_consume_commit(self):
        cap = self.broker.grant(self.lease, self.req)
        with self.assertRaises(Injected):
            self.broker.redeem(self.lease, cap, fail_at="before_commit")
        self.assertEqual(self.broker.state(self.req), ("issued", "pending"))
        with closing(self.open()) as other:
            other.redeem(self.lease, cap)
        self.assertEqual(len(self.requests), 1)

    def check_unknown(self, point, count):
        cap = self.broker.grant(self.lease, self.req)
        with self.assertRaises(Injected):
            self.broker.redeem(self.lease, cap, fail_at=point)
        with closing(self.open()) as other:
            self.assertEqual(other.state(self.req), ("consumed", "pending"))
            with self.assertRaises(Denied):
                other.redeem(self.lease, cap)
        self.assertEqual(len(self.requests), count)
        self.now = 130
        new = self.store.claim("worker-b", 30)
        # Test has joined the synchronous caller; trusted resolver only.
        self.store.settle(self.req, None, None)
        self.assertEqual(self.broker.state(self.req), ("consumed", "unknown"))
        with self.assertRaises(BudgetExceeded):
            self.store.reserve(new)
        print(point, "provider_calls", count, "ledger", self.broker.state(self.req))

    def test_failure_before_provider_call(self):
        self.check_unknown("after_consume", 0)

    def test_failure_after_provider_response(self):
        self.check_unknown("after_response", 1)


if __name__ == "__main__":
    unittest.main()
