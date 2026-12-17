"""Validate command receipts and produce a bounded, trusted report (no child file imports)."""
import base64
from dataclasses import dataclass
from command_contract import MAX_LOG,validate_command
from command_registry import ACTIVE,TERMINAL
from docker_backend import CID
from remote_sandbox import id_arg
from workspace_tools import canonical,digest,valid_text

@dataclass(frozen=True)
class Receipt:
    execution_id:str
    container_id:str|None
    state:str
    log:bytes
    truncated:bool
    exit_code:int|None
    oom:bool

    @property
    def status(self):
        if self.state in ACTIVE:return "running"
        if self.state in ("canceled","timed_out"):return self.state
        if self.oom:return "executor_error"
        return "passed" if self.exit_code==0 else "failed"

    def summary(self,payload):
        # ASCII preview bounded even after JSON escaping; full byte prefix lives
        # separately in the command receipt table, not in model history.
        preview="".join(c if c in "\n\t" or 32<=ord(c)<=126 else "?" for c in self.log[:480].decode("utf-8","replace"))
        return {"command":payload["command"],"manifest_id":payload["manifest_id"],"status":self.status,
                "ok":self.status=="passed","provider_state":self.state,"execution_id":self.execution_id,
                "container_id":self.container_id,"exit_code":self.exit_code,"oom":self.oom,
                "log_preview":preview,"log_bytes":len(self.log),"log_truncated":self.truncated}

    def report(self,payload):
        s=canonical(self.summary(payload))+"\n"
        if not valid_text(s,2048):raise ValueError("report too large")
        return s


def normalize_receipt(oid,sha,payload,obs,previous=None):
    validate_command(payload)
    if digest(payload)!=sha or not isinstance(obs,dict) or set(obs)!={"operation_id","digest","execution_id","state","result"} or obs["operation_id"]!=oid or obs["digest"]!=sha:raise ValueError("receipt binding")
    eid=id_arg(obs["execution_id"]);state=obs["state"];r=obs["result"]
    if state not in ACTIVE+TERMINAL or not isinstance(r,dict) or set(r)!={"container_id","exit_code","oom","log_b64","log_truncated"}:raise ValueError("unknown execution or invalid shape")
    cid=r["container_id"];code=r["exit_code"];oom=r["oom"];truncated=r["log_truncated"]
    if cid is not None and (not isinstance(cid,str) or not CID.fullmatch(cid)):raise ValueError("container identity")
    if type(oom) is not bool or type(truncated) is not bool or not isinstance(r["log_b64"],str) or len(r["log_b64"])>11000:raise ValueError("invalid log fields")
    log=base64.b64decode(r["log_b64"],validate=True)
    if len(log)>MAX_LOG or (code is not None and (type(code) is not int or not 0<=code<=255)):raise ValueError("invalid log/code")
    if state in ("created","starting","running","completed","timed_out") and cid is None:raise ValueError("missing container")
    if state in ("completed","timed_out") and code is None:raise ValueError("unconfirmed exit")
    if state in ACTIVE and (code is not None or oom):raise ValueError("premature exit")
    if state=="pending" and (cid is not None or log):raise ValueError("pending container evidence")
    receipt=Receipt(eid,cid,state,log,truncated,code,oom)
    if previous is not None:
        if previous.execution_id!=eid or (previous.container_id is not None and previous.container_id!=cid) or not log.startswith(previous.log) or (previous.truncated and not truncated):raise ValueError("receipt/log changed")
        if previous.state in TERMINAL or (state in ACTIVE and ACTIVE.index(state)<ACTIVE.index(previous.state)):raise ValueError("receipt state regressed")
    return receipt
