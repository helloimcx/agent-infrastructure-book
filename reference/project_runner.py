"""Independent project runner: materialize all files, execute fixed suite, collect one report."""
import argparse
import fcntl
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from execution_runner import run_child
from project_manifest import MAX_LOG, REPORT, content_digest, make_result, materialize, validate_manifest, validate_result
from project_journal import ProjectJournal

CHILD=Path(__file__).with_name("project_child.py").resolve()


def run_project(payload,canceled=lambda:False,publish=lambda _:None,timeout=5):
    validate_manifest(payload)
    with tempfile.TemporaryDirectory(prefix="agent-project-") as directory:
        root=Path(directory)
        inputs=root/"inputs"
        inputs.mkdir()
        materialize(payload,inputs)
        status,log,code=run_child([sys.executable,"-I","-B","-u",str(CHILD),str(inputs)],
            inputs,root/"output.log",canceled,publish,timeout,MAX_LOG)
        result=make_result(payload,status,log,code)
        if result["artifact"] is not None:
            # Only the trusted supervisor emits this report. No recursive
            # collection of arbitrary filesystem content from the child.
            artifact=root/"outputs"/REPORT
            artifact.parent.mkdir(parents=True)
            artifact.write_bytes(result["artifact"]["content"].encode("utf-8"))
            collected=artifact.read_bytes().decode("utf-8")
            result["artifact"]={"path":REPORT,"sha256":content_digest(collected),"content":collected}
        return validate_result(payload,result)


def serve(directory):
    with open(Path(directory)/"project-runner.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with closing(ProjectJournal(directory,initialize=True)) as journal:
            journal.recover_running()
            while True:
                job=journal.claim()
                if job is None:
                    time.sleep(.05)
                    continue
                oid,payload=job
                try:
                    result=run_project(payload,lambda:journal.canceled(oid),lambda log:journal.log(oid,log))
                except (OSError,ValueError,UnicodeError):
                    result=make_result(payload,"executor_error")
                journal.finish(oid,result)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--directory",default="/spool")
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    if args.check:
        with closing(ProjectJournal(args.directory)):
            pass
    else:
        serve(args.directory)
