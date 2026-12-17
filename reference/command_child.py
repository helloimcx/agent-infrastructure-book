"""Trusted container entrypoint. The unittest command executes untrusted Python INSIDE Docker."""
import ast
import sys
import unittest
from pathlib import Path


def main(command):
    root=Path("/workspace")
    if command=="python-check":
        count=0
        for path in sorted(root.rglob("*.py")):
            try: ast.parse(path.read_text(encoding="utf-8"),filename=str(path.relative_to(root)))
            except (SyntaxError,UnicodeError,ValueError):
                print("Invalid Python:",path.relative_to(root),flush=True);return 1
            count+=1;print("Checked",path.relative_to(root),flush=True)
        return 0 if count else 1
    if command=="python-unittest":
        sys.path.insert(0,str(root))
        suite=unittest.TestLoader().discover(str(root/"tests"),pattern="test_*.py")
        if not suite.countTestCases(): print("No tests discovered",flush=True);return 1
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    return 2


if __name__=="__main__": sys.exit(main(sys.argv[1]) if len(sys.argv)==2 else 2)
