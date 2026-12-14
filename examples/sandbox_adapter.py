"""Optional E2B smoke adapter; never runs commands on the host.

Only operator-triggered, fixed read-only smoke command is exposed.
This is not a reconnectable or durable command executor.
"""
import argparse
from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True)
class SmokeResult:
    environment_id: str
    stdout: str
    exit_code: int

class SandboxAdapter(Protocol):
    def smoke(self) -> SmokeResult: ...

class E2BAdapter:
    def __init__(self, factory=None):
        if factory is None:
            from e2b import Sandbox
            factory=Sandbox.create
        self.factory=factory

    def smoke(self):
        sandbox=self.factory(timeout=60)
        try:
            result=sandbox.commands.run("printf 'sandbox-ok\\n'",timeout=10)
            return SmokeResult(sandbox.sandbox_id,result.stdout,result.exit_code)
        finally:
            sandbox.kill()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true",help="explicitly allocate a billable E2B sandbox")
    args=p.parse_args()
    if not args.live:
        p.error("pass --live to allocate a sandbox")
    result=E2BAdapter().smoke()
    print(result)

if __name__=="__main__":
    main()
