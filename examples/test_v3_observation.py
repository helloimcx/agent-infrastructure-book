import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from metered_agent import MeteredStore, Profile
from remote_agent import RemoteStore, FixtureProvider, step
from v3_observation import snapshot


class ObservationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "metered.db"
        self.now = 100
        profile = Profile("http://127.0.0.1:12345/v1", "fixture", "fixture-account")
        self.store = MeteredStore(self.path, profile, lambda: self.now)
        self.addCleanup(self.store.close)
        self.rid = self.store.submit_task("one", "private fixture goal")[0]

    def test_lost_and_duplicated_telemetry(self):
        first = self.store.claim("a", 10)
        req = self.store.reserve(first)
        self.store.settle(req, "r1", {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5})
        self.now = 110
        second = self.store.claim("b", 10)
        self.store.finish_task(second, "fixture result")
        events = self.store.events(self.rid)
        claims = [e for e in events if e[1] == "claimed"]
        finish = [e for e in events if e[1] == "succeeded"]
        # Simulate an at-least-once collector with a duplicate claim and missing finish.
        wire = claims + claims[:1]
        self.assertEqual((len(wire), sum(e[1] == "succeeded" for e in wire)), (3, 0))
        self.assertEqual(len(finish), 1)
        observed = snapshot(self.path, "metered-chat-v1")
        self.assertEqual((observed["accepted"], observed["attempts"],
                          observed["runs"]["succeeded"], observed["reported_tokens"]), (1, 2, 1, 5))
        self.assertEqual(observed["usage"]["known"], 1)
        self.assertNotIn(self.rid, repr(observed))
        self.assertNotIn("private fixture goal", repr(observed))
        print("telemetry claims/finished=3/0; authority accepted/claims/succeeded=1/2/1")

    def test_failed_run_still_has_known_usage(self):
        lease = self.store.claim("a", 10)
        req = self.store.reserve(lease)
        self.store.settle(req, "r1", {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5})
        self.store.fail_task(lease)
        obs = snapshot(self.path, "metered-chat-v1")
        self.assertEqual((obs["runs"]["failed"], obs["runs"]["succeeded"],
                          obs["reported_tokens"]), (1, 0, 5))

    def test_pending_then_unknown_are_not_zero_usage(self):
        lease = self.store.claim("a", 10)
        req = self.store.reserve(lease)
        self.assertEqual(snapshot(self.path, "metered-chat-v1")["usage"],
                         {"pending": 1, "known": 0, "unknown": 0})
        self.store.settle(req, None, None)
        self.store.fail_task(lease)
        obs = snapshot(self.path, "metered-chat-v1")
        self.assertEqual(obs["usage"], {"pending": 0, "known": 0, "unknown": 1})
        self.assertEqual(obs["reported_tokens"], 0)

    def test_read_snapshot_while_writer_commits(self):
        self.store.db.execute("PRAGMA journal_mode=WAL")
        lease = self.store.claim("a", 10)
        req = self.store.reserve(lease)

        def writer():
            self.store.settle(req, "r1", {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5})
            self.store.finish_task(lease, "fixture result")

        old = snapshot(self.path, "metered-chat-v1", between_reads=writer)
        new = snapshot(self.path, "metered-chat-v1")
        self.assertEqual((old["runs"]["running"], old["usage"]["pending"], old["reported_tokens"]), (1, 1, 0))
        self.assertEqual((new["runs"]["succeeded"], new["usage"]["known"], new["reported_tokens"]), (1, 1, 5))
        print("WAL snapshot old=(running,pending,0), new=(succeeded,known,5)")

    def test_invalid_mode_and_new_state_fail_closed(self):
        with self.assertRaises(ValueError):
            snapshot(self.path, "remote-fixture")
        with self.store.transaction():
            self.store.db.execute("UPDATE runs SET state='new_state'")
        with self.assertRaises(ValueError):
            snapshot(self.path, "metered-chat-v1")

    def test_remote_unknown_not_terminal_or_receipt(self):
        path = self.path.with_name("remote.db")
        with closing(RemoteStore(path, lambda: self.now)) as store, closing(
                FixtureProvider(path.with_name("provider.db"), lambda: self.now)) as provider:
            rid = store.submit_task("probe", "fixture")[0]
            lease = store.claim("a", 10)
            store.prepare(lease, provider.identity)
            self.now = 110
            step(store, provider, "b")
            obs = snapshot(path, "remote-fixture")
            self.assertEqual((obs["runs"]["needs_reconciliation"], obs["operations"]["unknown"],
                              obs["runs"]["succeeded"], obs["attempts"]), (1, 1, 0, 2))
            self.assertEqual(provider.db.execute("SELECT count(*) FROM executions").fetchone(), (0,))
            self.assertNotIn("reported_tokens", obs)
            print("remote parked/unknown/succeeded=1/1/0; provider rows=0")


if __name__ == "__main__":
    unittest.main()
