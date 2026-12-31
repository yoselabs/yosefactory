from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ALLOWED = {"uv"}


def tools(text: str) -> dict[str, object]:
    return {k: v for k, v in tomllib.loads(text).get("tool", {}).items() if k not in ALLOWED}


def main(ref: str) -> int:
    shown = subprocess.run(["git", "show", f"{ref}:pyproject.toml"], capture_output=True, text=True, check=False)
    if shown.returncode != 0:
        return 0
    path = Path("pyproject.toml")
    now = tools(path.read_text(encoding="utf-8")) if path.is_file() else {}
    before = tools(shown.stdout)
    changed = sorted(k for k in before.keys() | now.keys() if before.get(k) != now.get(k))
    for name in changed:
        sys.stdout.write(f"pyproject.toml [tool.{name}]\n")
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
