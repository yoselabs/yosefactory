# ruff: noqa: INP001 (a script the checks run by path, not a package)
"""api_dump <excluded path>...: the public surface of every tracked .py file outside the excluded paths, one sorted line per name.

Read with ``ast`` only (the code is never imported). A line is ``<file>: <kind> <name><signature>``. Defaults are shown as ``...``:
their count is part of the surface, their spelling is not. Files and folders whose name starts with ``_`` are private (not ``__init__``).
"""

import ast
import subprocess
import sys
from pathlib import Path

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _public(name: str) -> bool:
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    args.defaults = [ast.Constant(...) for _ in args.defaults]
    args.kw_defaults = [d and ast.Constant(...) for d in args.kw_defaults]
    marks = "".join(f"@{ast.unparse(d)} " for d in node.decorator_list)
    kind = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{marks}{kind} {{}}({ast.unparse(args)}){returns}"


def _names(node: ast.stmt) -> list[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    return [t.id for t in targets if isinstance(t, ast.Name)]


def _class(node: ast.ClassDef) -> list[str]:
    lines = [f"class {node.name}({', '.join(ast.unparse(b) for b in node.bases)})"]
    for item in node.body:
        if isinstance(item, _DEFS) and _public(item.name):
            lines.append(_signature(item).format(f"{node.name}.{item.name}"))
        elif isinstance(item, ast.AnnAssign):
            lines.extend(f"field {node.name}.{n}: {ast.unparse(item.annotation)}" for n in _names(item) if _public(n))
    return lines


def _surface(tree: ast.Module) -> list[str]:
    lines: list[str] = []
    for node in tree.body:
        if isinstance(node, _DEFS) and _public(node.name):
            lines.append(_signature(node).format(node.name))
        elif isinstance(node, ast.ClassDef) and _public(node.name):
            lines.extend(_class(node))
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            for name in _names(node):
                if name == "__all__" and node.value is not None:
                    lines.append(f"__all__ = {ast.unparse(node.value)}")
                elif not name.startswith("_"):
                    lines.append(f"name {name}")
    return lines


def main(excluded: list[str]) -> None:
    skip = tuple(p.rstrip("/") for p in excluded)
    files = subprocess.run(("git", "ls-files", "-z", "--", "*.py"), check=True, capture_output=True, text=True).stdout.split("\0")
    out: list[str] = []
    for path in filter(None, files):
        parts = path.split("/")
        if any(path == s or path.startswith(s + "/") for s in skip) or any(p.startswith("_") and p != "__init__.py" for p in parts):
            continue
        try:
            lines = _surface(ast.parse(Path(path).read_text(encoding="utf-8")))
        except (OSError, SyntaxError, ValueError) as error:
            lines = [f"unreadable ({type(error).__name__})"]
        out.extend(f"{path}: {line}" for line in lines)
    sys.stdout.write("".join(f"{line}\n" for line in sorted(out)))


if __name__ == "__main__":
    main(sys.argv[1:])
