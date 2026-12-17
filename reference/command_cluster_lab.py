"""Start/stop local trusted command-provider processes for the two-node lab.

No daemon socket mount. Operator owns this directory and the host processes.
"""
import os
import argparse
import subprocess
import sys
import time
import signal
from pathlib import Path
from contextlib import closing

from command_service import CommandRemoteDriver
from remote_sandbox import TransportUnavailable
from command_registry import CommandRegistry
from docker_backend import DockerBackend

SCRIPT=Path(__file__).with_name("command_service.py").resolve()


def pidfile(root,node,role):return root/f"{node}-{role}.pid"

def start(root,node,role,image,port,control,worker):
    path=pidfile(root,node,role)
    if path.exists():raise ValueError("process already recorded; stop it first")
    argv=[sys.executable,str(SCRIPT),"--role",role,"--root",str(root/node),"--image",image,"--capacity","1"]
    env={"PATH":os.environ["PATH"],"LANG":"C.UTF-8","PYTHONDONTWRITEBYTECODE":"1"}
    if role=="server":
        argv+=["--bind","127.0.0.1","--port",str(port),"--allow-insecure-http"]
        env.update(AGENT_PROVIDER_CONTROL_TOKEN=control,AGENT_PROVIDER_WORKER_TOKEN=worker)
    with (root/f"{node}-{role}.log").open("ab") as log:
        proc=subprocess.Popen(argv,env=env,stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True)
    path.write_text(str(proc.pid))
    time.sleep(.1)
    if proc.poll() is not None:raise RuntimeError("provider process exited; inspect local lab log")


def stop(root,node,role):
    path=pidfile(root,node,role)
    if not path.exists():return
    pid=int(path.read_text())
    # Linux lab: validate ownership of this process via exact /proc argv,
    # not only a stale reusable PID. Never kill an unrelated process.
    try:
        args=Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        expected= [str(SCRIPT).encode(), b"--role",role.encode(),b"--root",str(root/node).encode()]
        if args[1:6]==expected:os.kill(pid,signal.SIGTERM)
        elif args and args[0]:raise ValueError("PID no longer belongs to lab process")
    except (FileNotFoundError,ProcessLookupError):pass
    path.unlink()


def main():
    p=argparse.ArgumentParser();p.add_argument("--root",required=True);p.add_argument("--node",choices=("a","b"),required=True);p.add_argument("--action",choices=("start","stop-server","start-server","stop-supervisor","start-supervisor","stop"),required=True)
    a=p.parse_args();root=Path(a.root).resolve();root.mkdir(mode=0o700,parents=True,exist_ok=True);node=a.node;port=8781 if node=="a" else 8782
    if a.action.startswith("stop"):
        for role in (("server","supervisor") if a.action=="stop" else (a.action.split("-")[1],)):stop(root,node,role)
        return
    image=os.environ["AGENT_COMMAND_IMAGE_ID"];control=os.environ[f"AGENT_NODE_{node.upper()}_CONTROL_TOKEN"];worker=os.environ[f"AGENT_NODE_{node.upper()}_WORKER_TOKEN"]
    if a.action=="start":
        with closing(CommandRegistry(root/node,DockerBackend(image),1,initialize=True)):pass
    roles=("supervisor","server") if a.action=="start" else (a.action.split("-")[1],)
    for role in roles:start(root,node,role,image,port,control,worker)
    if "server" in roles:
        end=time.monotonic()+15
        while time.monotonic()<end:
            try:
                client=CommandRemoteDriver(f"http://127.0.0.1:{port}",control,"control",allow_http=True,timeout=1);client.capabilities();return
            except TransportUnavailable:time.sleep(.2)
        raise RuntimeError("provider not reachable")


if __name__=="__main__":main()
