"""R1 control-plane replay demo over actual loopback HTTP, with a temporary DB.

The accepted task is pure word counting, not the repair tool or a real PR.
The client discards its first HTTP acknowledgement; the server's committed
state is observed independently for the experiment, not by the retry client.
"""
import http.client
import json
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agent_server import AgentStore, make_server, run_once


def run_demo():
    with tempfile.TemporaryDirectory(prefix="miniagent-acceptance-") as tmp:
        path = Path(tmp) / "runs.db"
        token = "local-demo-only"
        server = make_server(path, token, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        headers = {"Authorization": "Bearer " + token,
                   "Idempotency-Key": "r1-submit",
                   "Content-Type": "application/json"}
        base = "http://127.0.0.1:" + str(server.server_port)

        def request(route, goal=None, cursor=None):
            h = dict(headers)
            if cursor is not None:
                h["Last-Event-ID"] = str(cursor)
            req = Request(base + route, headers=h,
                          data=None if goal is None else json.dumps({"goal": goal}).encode())
            try:
                response = urlopen(req, timeout=5)
            except HTTPError as error:
                response = error
            with response:
                body = response.read().decode()
                if response.headers.get("Content-Type", "").startswith("application/json"):
                    body = json.loads(body)
                return response.status, body

        try:
            goal = "repair the test"
            # Send the complete request over TCP, but do not read its response.
            with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)) as conn:
                conn.request("POST", "/runs", json.dumps({"goal": goal}), headers)

            # The experiment has an independent oracle: wait for durable acceptance.
            # A real retry client has no need for access to this database.
            deadline = time.monotonic() + 5
            with closing(AgentStore(path)) as observer:
                while True:
                    row = observer.db.execute(
                        "SELECT run_id FROM requests WHERE request_key=?", ("r1-submit",)).fetchone()
                    if row:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("first request was not durably accepted")
                    time.sleep(0.02)
                accepted_id = row[0]
                initial = [list(e) for e in observer.events(accepted_id)]

            retry_status, retry = request("/runs", goal)
            conflict_status, _ = request("/runs", "different goal")
            if not run_once(path, "worker-A"):
                raise RuntimeError("worker did not claim the accepted run")

            _, result = request("/runs/" + accepted_id)
            _, stream = request("/runs/" + accepted_id + "/events", cursor=2)
            with closing(AgentStore(path)) as observer:
                count = observer.db.execute("SELECT count(*) FROM requests").fetchone()[0]
                events = [list(e) for e in observer.events(accepted_id)]

            return {
                "retry_status": retry_status,
                "changed_goal_status": conflict_status,
                "same_run": retry.get("run_id") == accepted_id,
                "requests_count": count,
                "initial_events": initial,
                "final_state": result["state"],
                "final_result": result["result"],
                "events": events,
                "replay_after_2": [int(line.split(":")[1]) for line in stream.splitlines()
                                   if line.startswith("id:")],
            }
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
