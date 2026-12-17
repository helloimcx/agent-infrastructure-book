"""Trusted host-only Docker Engine adapter. Never mount the daemon socket in a job."""
import json
import os
import re
import subprocess
from pathlib import Path
from command_contract import COMMANDS,MAX_LOG

IMAGE=re.compile(r"sha256:[a-f0-9]{64}")
CID=re.compile(r"[a-f0-9]{64}")
NAME=re.compile(r"agentcmd-[a-f0-9]{32}-[a-f0-9]{32}")

class EngineUnavailable(OSError): pass


class DockerBackend:
    def __init__(self,image,socket="/var/run/docker.sock"):
        if not isinstance(image,str) or not IMAGE.fullmatch(image): raise ValueError("immutable local image ID required")
        p=Path(socket)
        if not p.is_absolute() or not p.is_socket(): raise ValueError("local Unix Docker socket required")
        self.image=image;self.prefix=["docker","--host","unix://"+str(p)]
        self.env={"PATH":os.defpath+":/usr/local/bin","LANG":"C.UTF-8","DOCKER_CONFIG":"/nonexistent"}
        found=self._run("image","inspect","--format","{{.Id}}",image).stdout.decode().strip()
        if found!=image: raise ValueError("image identity mismatch")

    def _run(self,*args,missing=False):
        try: r=subprocess.run(self.prefix+list(args),env=self.env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=8,check=False)
        except (OSError,subprocess.TimeoutExpired): raise EngineUnavailable("Docker RPC unavailable") from None
        if r.returncode:
            # Only a Docker inspect's explicit not-found result proves absence.
            msg=r.stderr.decode("utf-8","replace")
            if missing and ("No such object:" in msg or "No such container:" in msg): return None
            raise EngineUnavailable("Docker RPC failed")
        return r

    def health(self):
        return self._run("image","inspect","--format","{{.Id}}",self.image).stdout.decode().strip()==self.image

    def create(self,name,labels,workspace,command):
        if not NAME.fullmatch(name) or command not in COMMANDS: raise ValueError("invalid container request")
        workspace=Path(workspace).resolve()
        if not workspace.is_dir() or any(c in str(workspace) for c in (",","\n","\r")): raise ValueError("invalid input mount")
        argv=["container","create","--name",name,"--pull","never","--network","none","--read-only","--cap-drop","ALL","--security-opt","no-new-privileges:true","--pids-limit","32","--memory","128m","--memory-swap","128m","--cpus","0.5","--user","10001:10001","--init","--restart","no","--log-driver","local","--log-opt","max-size=128k","--log-opt","max-file=2","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777","--mount",f"type=bind,source={workspace},target=/workspace,readonly","--workdir","/workspace","--entrypoint","/usr/local/bin/python"]
        for k,v in sorted(labels.items()): argv.extend(("--label",k+"="+v))
        argv.extend((self.image,"-I","-B","-u","/opt/agent/command_child.py",command))
        cid=self._run(*argv).stdout.decode().strip()
        if not CID.fullmatch(cid): raise EngineUnavailable("invalid Docker create response")
        return cid

    def inspect(self,ref):
        if not (CID.fullmatch(ref) or NAME.fullmatch(ref)): raise ValueError("invalid container reference")
        r=self._run("container","inspect",ref,missing=True)
        if r is None:return None
        try:
            x=json.loads(r.stdout)[0];s=x["State"]
            return {"id":x["Id"],"image":x["Image"],"labels":x["Config"]["Labels"],"status":s["Status"],"exit_code":s["ExitCode"],"oom":s["OOMKilled"]}
        except (ValueError,KeyError,IndexError,TypeError): raise EngineUnavailable("invalid inspection response") from None

    def start(self,cid): self._run("container","start",cid)
    def kill(self,cid): self._run("container","kill",cid)
    def remove(self,cid): self._run("container","rm",cid)

    def logs(self,cid):
        # Never buffer unbounded output. Docker logs is an observation, not a
        # command retry. Kill only the local CLI if the byte cap is reached.
        try:
            with subprocess.Popen(self.prefix+["container","logs",cid],env=self.env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as p:
                import selectors,time
                with selectors.DefaultSelector() as sel:
                    sel.register(p.stdout,selectors.EVENT_READ);deadline=time.monotonic()+8;data=bytearray()
                    try:
                        while len(data)<=MAX_LOG:
                            if not sel.select(max(0,deadline-time.monotonic())): raise EngineUnavailable("Docker logs timeout")
                            chunk=os.read(p.stdout.fileno(),MAX_LOG+1-len(data))
                            if not chunk: break
                            data.extend(chunk)
                        if len(data)>MAX_LOG:
                            p.kill();p.wait();return bytes(data[:MAX_LOG]),True
                        if p.wait(timeout=max(.1,deadline-time.monotonic()))!=0: raise EngineUnavailable("Docker logs unavailable")
                        return bytes(data),False
                    finally:
                        if p.poll() is None: p.kill();p.wait()
        except (OSError,subprocess.TimeoutExpired): raise EngineUnavailable("Docker logs unavailable") from None
