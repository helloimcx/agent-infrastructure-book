"""Trusted two-module test suite, executing only the existing arithmetic AST subset."""
import runpy
import sys
from pathlib import Path

parse_source = runpy.run_path(str(Path(__file__).with_name("calculator_child.py")))["parse_source"]
CASES=((2,3,4,9),(-4,1,2,-1),(0,0,0,0),(7,-9,-3,-5))


def load(path):
    tree=parse_source(path.read_bytes().decode("utf-8"))
    env={"__builtins__":{}}
    exec(compile(tree,path.name,"exec"),env,env)
    return env["add"]


def main(root):
    try:
        calculator=load(Path(root)/"src/calculator.py")
        adjustment=load(Path(root)/"src/adjustment.py")
    except (SyntaxError,ValueError,UnicodeError,RecursionError):
        print("Rejected: project contains unsupported source.",flush=True)
        return 2
    passed=0
    for a,b,c,expected in CASES:
        actual=adjustment(calculator(a,b),c)
        ok=type(actual) is int and actual==expected
        passed+=int(ok)
        print(f"{'PASS' if ok else 'FAIL'} combine({a}, {b}, {c}): got {actual}, expected {expected}",flush=True)
    print(f"{passed}/{len(CASES)} passed",flush=True)
    return 0 if passed==len(CASES) else 1


if __name__=="__main__":
    sys.exit(main(sys.argv[1]) if len(sys.argv)==2 else 2)
