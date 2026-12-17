"""Singleton executor: materialize a snapshot in tmpfs and run fixed tests."""
import argparse
import fcntl
import os
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from execution_journal import Journal, MAX_LOG, make_result, validate_payload

CHILD = Path(__file__).with_name("calculator_child.py").resolve()


def run_child(argv,directory,log_path,canceled,publish,timeout,max_log=MAX_LOG):
    log,status,code="",None,None
    with log_path.open("wb") as out, log_path.open("rb") as reader:
        if canceled():
            return "canceled","",None
        child=subprocess.Popen(argv,cwd=directory,env={"PATH":os.defpath,"LANG":"C.UTF-8"},
            stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,close_fds=True)
        try:
            deadline=time.monotonic()+timeout
            while True:
                new=reader.read(max(0,max_log-len(log))).decode("utf-8","replace")
                if new:
                    log=(log+new)[:max_log]
                    publish(log)
                code=child.poll()
                if code is not None:
                    status={0:"passed",1:"failed",2:"rejected"}.get(code,"executor_error")
                    break
                if canceled():
                    status="canceled"
                    break
                if time.monotonic()>=deadline:
                    status="timed_out"
                    break
                time.sleep(.025)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()
        log=(log+reader.read(max(0,max_log-len(log))).decode("utf-8","replace"))[:max_log]
        publish(log)
    return status,log,code


def run_snapshot(payload,canceled=lambda:False,publish=lambda _:None,timeout=5):
    validate_payload(payload)
    with tempfile.TemporaryDirectory(prefix="agent-exec-") as directory:
        source=Path(directory)/"calculator.py"
        source.write_bytes(payload["content"].encode("utf-8"))
        status,log,code=run_child([sys.executable,"-I","-B","-u",str(CHILD),str(source)],
            directory,Path(directory)/"output.log",canceled,publish,timeout)
        return make_result(payload,status,log,code)


def serve(directory):
    # Linux/local-volume singleton. A restart after kill marks running jobs unknown.
    with open(Path(directory)/"runner.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with closing(Journal(directory,initialize=True)) as journal:
            journal.recover_running()
            while True:
                job=journal.claim()
                if job is None:
                    time.sleep(.05)
                    continue
                oid,payload=job
                try:
                    result=run_snapshot(payload,lambda:journal.canceled(oid),lambda log:journal.log(oid,log))
                except (OSError,ValueError,UnicodeError):
                    result=make_result(payload,"executor_error")
                journal.finish(oid,result)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="/spool")
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    if args.check:
        with closing(Journal(args.directory)):
            pass
    else:
        serve(args.directory)

