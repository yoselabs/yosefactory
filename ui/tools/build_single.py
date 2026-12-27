"""Build the shell as one self-contained file, ui/built/index.html, which `python -m yosefactory.serve` serves by default.

    python ui/tools/build_single.py        (needs pnpm install in ui/ once)

The result is committed, so starting the factory needs no node.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

UI = Path(__file__).resolve().parents[1]


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        subprocess.run(
            ("npx", "vite", "build", "--base", "./", "--outDir", str(out), "--emptyOutDir"), cwd=UI / "apps" / "shell", check=True
        )
        html = (out / "index.html").read_text(encoding="utf-8")
        css = "".join(p.read_text(encoding="utf-8") for p in sorted((out / "assets").glob("*.css")))
        js = "".join(p.read_text(encoding="utf-8") for p in sorted((out / "assets").glob("*.js")))
    html = re.sub(r"<link[^>]*stylesheet[^>]*>", "", html)
    html = re.sub(r"<script[^>]*src=[^>]*></script>", "", html)
    html = html.replace("</head>", f"<style>{css}</style></head>").replace(
        "</body>", f'<script type="module">{js.replace("</script", "<\\/script")}</script></body>'
    )
    target = UI / "built" / "index.html"
    target.parent.mkdir(exist_ok=True)
    target.write_text(html, encoding="utf-8")
    print(f"{target} ({len(html) // 1024} KB)")


if __name__ == "__main__":
    main()
