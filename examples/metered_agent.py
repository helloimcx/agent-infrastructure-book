"""Single-host model profile and request accounting lab, not a billing system."""
import argparse
import hashlib
import json
import os
import re
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, asdict

from agent_server import AgentStore, make_server
from minimal_harness import Harness
from model_adapter import ChatAdapter
from persistent_runtime import LostLease

class BudgetExceeded(RuntimeError):
    pass

@dataclass(frozen=True)
class Profile:
    base_url: str
    model: str
    credential_ref: str
    max_calls: int = 8
    reported_token_limit: int = 10000
    timeout: int = 20
    contract: str = "chat-analyze-v1"

    def __post_init__(self):
        # Validate transport without needing the actual key on the API process.
        ChatAdapter(self.base_url,"not-a-real-key",self.model,self.timeout)
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}",self.credential_ref):
            raise ValueError("credential_ref must be a non-secret label")
        if not 1<=self.max_calls<=32 or not 1<=self.reported_token_limit<=10000000:
            raise ValueError("invalid demo budget")
        if self.contract!="chat-analyze-v1":
            raise ValueError("unsupported adapter contract")

    def canonical(self):
        return json.dumps(asdict(self),sort_keys=True,separators=(",",":"))

    @property
    def version(self):
        return hashlib.sha256(self.canonical().encode()).hexdigest()

    @classmethod
    def from_env(cls):
        return cls(os.environ["AGENT_MODEL_BASE_URL"],os.environ["AGENT_MODEL_NAME"],
                   os.environ["AGENT_MODEL_CREDENTIAL_REF"],
                   int(os.environ.get("AGENT_MODEL_MAX_CALLS","8")),
                   int(os.environ.get("AGENT_MODEL_REPORTED_TOKEN_LIMIT","10000")))

class MeteredStore(AgentStore):
    store_mode="metered-chat-v1"

    def __init__(self,path,profile,clock=time.time):
        super().__init__(path,clock)
        self.profile=profile
        try:
            with self.transaction():
                self.db.execute("""CREATE TABLE IF NOT EXISTS model_profile (
                   id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL, config TEXT NOT NULL)""")
                row=self.db.execute("SELECT version,config FROM model_profile WHERE id=1").fetchone()
                if row is None:
                    if self.db.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
                        raise ValueError("cannot bind a profile to existing unbound runs")
                    self.db.execute("INSERT INTO model_profile VALUES(1,?,?)",
                                    (profile.version,profile.canonical()))
                elif row!=(profile.version,profile.canonical()):
                    raise ValueError("model profile mismatch; use a new demo database")
                self.db.execute("""CREATE TABLE IF NOT EXISTS model_usage (
                   request_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, epoch INTEGER NOT NULL,
                   profile_version TEXT NOT NULL, state TEXT NOT NULL,
                   prompt_tokens INTEGER, completion_tokens INTEGER, total_tokens INTEGER,
                   response_id TEXT)""")
                self.db.execute("CREATE INDEX IF NOT EXISTS model_usage_run ON model_usage(run_id)")
        except BaseException:
            self.close()
            raise

    def summary(self,run_id):
        row=self.db.execute("""SELECT COUNT(*),
            COALESCE(SUM(CASE WHEN state='known' THEN 1 ELSE 0 END),0),
            COALESCE(SUM(CASE WHEN state='unknown' THEN 1 ELSE 0 END),0),
            COALESCE(SUM(CASE WHEN state='pending' THEN 1 ELSE 0 END),0),
            COALESCE(SUM(total_tokens),0)
            FROM model_usage WHERE run_id=?""",(run_id,)).fetchone()
        return dict(zip(("reserved_calls","known_calls","unknown_calls","pending_calls",
                         "reported_total_tokens"),row))

    def task(self,run_id):
        with self.transaction():
            task=super().task(run_id)
            if task is not None:
                task["model_profile"]=self.profile.version
                task["usage"]=self.summary(run_id)
            return task

    def reserve(self,lease):
        # Reserve under the same ownership transaction, before any provider request.
        with self.transaction():
            self._owned(lease,self.clock())
            usage=self.summary(lease.run_id)
            if (usage["reserved_calls"]>=self.profile.max_calls
                or usage["reported_total_tokens"]>=self.profile.reported_token_limit
                or usage["pending_calls"] or usage["unknown_calls"]):
                raise BudgetExceeded("request or reported-token budget exhausted or uncertain")
            request_id=uuid.uuid4().hex
            self.db.execute("INSERT INTO model_usage VALUES (?,?,?,?,'pending',NULL,NULL,NULL,NULL)",
                (request_id,lease.run_id,lease.epoch,self.profile.version))
            self._event(lease.run_id,"model_request_reserved",lease.epoch)
            return request_id

    def settle(self,request_id,response_id,usage):
        # Usage is an observation of a dispatched request, NOT a Run transition.
        # Accept late accounting even if the worker lost its execution lease.
        values=None
        if isinstance(usage,dict):
            tokens=tuple(usage.get(k) for k in ("prompt_tokens","completion_tokens","total_tokens"))
            if all(type(v) is int and 0<=v<=1000000000 for v in tokens) and tokens[0]+tokens[1]==tokens[2]:
                values=tokens
        rid=response_id if isinstance(response_id,str) and len(response_id)<=256 else None
        state="known" if values is not None else "unknown"
        with self.transaction():
            self.db.execute("""UPDATE model_usage SET state=?,prompt_tokens=?,completion_tokens=?,
                total_tokens=?,response_id=? WHERE request_id=? AND state='pending'""",
                (state,*(values or (None,None,None)),rid,request_id))

def run_metered_once(store,worker,adapter,ttl=90):
    if (adapter.url,adapter.model,adapter.timeout)!=(store.profile.base_url.rstrip("/")+"/chat/completions",
                                                     store.profile.model,store.profile.timeout):
        raise ValueError("adapter does not match bound profile")
    store.reap_canceled()
    lease=store.claim(worker,ttl)
    if lease is None: return False
    try:
        goal=store.goal(lease.run_id)
        store.append(lease,"analysis_started")
        def guarded_model(messages):
            store.renew(lease,ttl)
            request_id=store.reserve(lease)
            try:
                return adapter(messages,on_usage=lambda rid,usage:store.settle(request_id,rid,usage))
            finally:
                # Only pending rows change; known observations are never erased.
                store.settle(request_id,None,None)
        def analyze(args):
            store.renew(lease,ttl)
            return "words="+str(len(args["text"].split()))
        harness=Harness(guarded_model,{"analyze":(
            lambda a:isinstance(a,dict) and set(a)=={"text"} and a["text"]==goal,
            analyze)},max_steps=store.profile.max_calls)
        result=harness.run(goal)
        store.finish_task(lease,result)
    except LostLease:
        store.acknowledge_cancel(lease)
    except Exception as exc:
        try:
            if isinstance(exc,BudgetExceeded):
                store.append(lease,"model_budget_blocked")
            store.fail_task(lease)
        except LostLease:
            store.acknowledge_cancel(lease)
    return True

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("api","worker"),required=True)
    p.add_argument("--db",default="metered-demo.db")
    p.add_argument("--port",type=int,default=8765)
    args=p.parse_args()
    try:
        profile=Profile.from_env()
    except (ValueError,KeyError):
        p.error("configure the non-secret model profile environment")
    if args.role=="api":
        token=os.environ.get("AGENT_DEMO_TOKEN")
        if not token: p.error("set AGENT_DEMO_TOKEN")
        with make_server(args.db,token,args.port,store_factory=lambda path:MeteredStore(path,profile)) as server:
            try: server.serve_forever()
            except KeyboardInterrupt: pass
    else:
        key=os.environ.get("AGENT_MODEL_API_KEY")
        if not key: p.error("set AGENT_MODEL_API_KEY in the worker only")
        adapter=ChatAdapter(profile.base_url,key,profile.model,profile.timeout)
        with closing(MeteredStore(args.db,profile)) as store:
            worker=uuid.uuid4().hex
            try:
                while True:
                    if not run_metered_once(store,worker,adapter): time.sleep(.1)
            except KeyboardInterrupt: pass

if __name__=="__main__": main()
