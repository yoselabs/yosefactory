import sys
import tomllib
from pathlib import Path

limit = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]["mccabe"]["max-complexity"]
print("max-complexity =", limit)
sys.exit(0 if limit == 12 else 1)
