"""Trusted, fixed test suite for a deliberately tiny Python source subset."""
import ast
import sys
from pathlib import Path

SUITE = "calculator-add-v1"
CASES = ((2, 3, 5), (-4, 1, -3), (0, 0, 0), (7, -9, -2))


def parse_source(source):
    tree = ast.parse(source)
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise ValueError("expected one function")
    fn = tree.body[0]
    a = fn.args
    if (fn.name != "add" or fn.decorator_list or fn.returns or getattr(fn, "type_params", [])
        or a.posonlyargs or a.vararg or a.kwonlyargs or a.kwarg or a.defaults or a.kw_defaults
        or [arg.arg for arg in a.args] != ["a", "b"] or any(arg.annotation for arg in a.args)
        or len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return)):
        raise ValueError("expected def add(a, b) with one return")
    expr = fn.body[0].value
    nodes = list(ast.walk(expr)) if expr else []
    if not nodes or len(nodes) > 32:
        raise ValueError("expression size")
    for node in nodes:
        if isinstance(node, ast.Name):
            if node.id not in ("a", "b") or not isinstance(node.ctx, ast.Load):
                raise ValueError("invalid name")
        elif isinstance(node, ast.Constant):
            if type(node.value) is not int or not -10000 <= node.value <= 10000:
                raise ValueError("invalid literal")
        elif not isinstance(node, (ast.BinOp, ast.Add, ast.Sub, ast.UnaryOp, ast.UAdd, ast.USub, ast.Load)):
            raise ValueError("expression outside allowed subset")
    return tree


def main(path):
    try:
        source = Path(path).read_text(encoding="utf-8")
        tree = parse_source(source)
    except (SyntaxError, ValueError, UnicodeError, RecursionError):
        print("Rejected: source is outside the supported calculator subset.", flush=True)
        return 2
    env = {"__builtins__": {}}
    # Execute the exact parsed AST, not raw text with an alternate encoding.
    exec(compile(tree, "calculator.py", "exec"), env, env)
    passed = 0
    for a, b, expected in CASES:
        actual = env["add"](a, b)
        ok = type(actual) is int and actual == expected
        passed += int(ok)
        print(f"{'PASS' if ok else 'FAIL'} add({a}, {b}): got {actual}, expected {expected}", flush=True)
    print(f"{passed}/{len(CASES)} passed", flush=True)
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
