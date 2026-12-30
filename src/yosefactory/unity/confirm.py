"""Confirm on a real Mac what the Unity slot design assumes. Run once: ``python3 src/yosefactory/unity/confirm.py <project>``.

The project is only read: every Editor run happens in two throwaway copies (APFS clones on macOS) under
``$YOSE_CONFIRM_DIR`` (default ``~/.cache/yose-unity-confirm``)``/<time>``. Each question prints one ``Qn ...`` line, saved
to ``answers.txt`` there; paste that file back. Standard library only, so it runs without the factory installed.

Knobs: ``YOSE_UNITY`` (Editor binary), ``YOSE_CONFIRM_TIMEOUT`` (seconds per run, 1800), ``YOSE_CONFIRM_PAUSE`` (seconds
before a second start or a kill, 8), ``YOSE_CONFIRM_ONLY="3 6"`` (only these questions; 1 and 2 always run).
"""

from __future__ import annotations

import argparse
import contextlib
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

BATCH = ("-batchmode", "-quit", "-nographics")
LICENCE = re.compile(r"[Ll]icens.*([Ee]rror|[Ff]ail)|No valid Unity Editor license|entitlement")
TWICE = re.compile(r"another Unity instance|Multiple Unity instances")
PROBE = Path(__file__).resolve().parent / "YoseProbe.cs"


@dataclass(slots=True)
class Run:
    proc: subprocess.Popen[bytes]
    log: Path
    began: float
    code: int | None = None
    secs: int = 0

    def text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.is_file() else ""

    def first(self, pattern: re.Pattern[str]) -> str:
        return next((line.strip() for line in self.text().splitlines() if pattern.search(line)), "(no such line)")

    def seen(self, *texts: str) -> str:
        return " ".join(f"[{t}]" for t in texts if t in self.text()) or "none"


class Confirm:
    def __init__(self, project: Path, unity: Path, work: Path) -> None:
        self.project, self.unity, self.work = project, unity, work
        self.limit = float(os.environ.get("YOSE_CONFIRM_TIMEOUT", "1800"))
        self.pause = float(os.environ.get("YOSE_CONFIRM_PAUSE", "8"))
        self.a, self.b = work / "A", work / "B"

    def say(self, line: str) -> None:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        with (self.work / "answers.txt").open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    def start(self, name: str, copy: Path, *args: str) -> Run:
        log = self.work / f"{name}.log"
        argv = (str(self.unity), "-projectPath", str(copy), "-logFile", str(log), *args)
        proc = subprocess.Popen(argv, cwd=self.work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return Run(proc, log, time.monotonic())

    def wait(self, run: Run) -> Run:
        try:
            run.code = run.proc.wait(self.limit)
        except subprocess.TimeoutExpired:
            self.kill(run)
            run.code = -9
        run.secs = round(time.monotonic() - run.began)
        return run

    def kill(self, run: Run) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(run.proc.pid, signal.SIGKILL)
        run.proc.wait()

    def go(self, name: str, copy: Path, *args: str) -> Run:
        return self.wait(self.start(name, copy, *args))

    def clone(self, copy: Path) -> int:
        began = time.monotonic()
        how = ("cp", "-Rc") if platform.system() == "Darwin" else ("cp", "-R")
        subprocess.run((*how, str(self.project), str(copy)), check=True)
        shutil.rmtree(copy / "Temp", ignore_errors=True)  # a copy never carries a live Editor's lock
        return round(time.monotonic() - began)

    def q1_q2(self, version: str) -> None:
        contents = self.unity.parent.parent
        merge = next(
            (f"Contents/{d}/UnityYAMLMerge" for d in ("Helpers", "Tools") if (contents / d / "UnityYAMLMerge").is_file()), "not found"
        )
        self.say(f"Q1 editor: {version} at {self.unity}; UnityYAMLMerge: {merge}")
        before = shutil.disk_usage(self.work).free
        a_secs, b_secs = self.clone(self.a), self.clone(self.b)
        fell = (before - shutil.disk_usage(self.work).free) // (1024 * 1024)
        self.say(f"Q2 clone: A {a_secs}s, B {b_secs}s; free space fell by {fell} MB for two copies (near 0 means copy-on-write)")

    def q3(self) -> None:
        run = self.go("q3", self.a, *BATCH)
        imports = run.text().count("Start importing")
        marks = run.seen("Exiting batchmode successfully now!", "Batchmode quit successfully invoked")
        self.say(f"Q3 cloned Library: exit {run.code} in {run.secs}s; {imports} 'Start importing' lines; markers: {marks}")

    def q4(self) -> None:
        first, second = self.start("q4a", self.a, *BATCH), self.start("q4b", self.b, *BATCH)
        self.wait(first)
        self.wait(second)
        lines = [" | ".join([ln.strip() for ln in r.text().splitlines() if LICENCE.search(ln)][:3]) or "none" for r in (first, second)]
        self.say(f"Q4 two Editors at once: exit A {first.code}, exit B {second.code}; licence lines A: {lines[0]}; B: {lines[1]}")

    def q5(self) -> None:
        first = self.start("q5first", self.a, *BATCH)
        time.sleep(self.pause)
        held = "yes" if (self.a / "Temp" / "UnityLockfile").exists() else "no"
        second = self.go("q5second", self.a, *BATCH)
        self.wait(first)
        self.say(
            f"Q5 same project twice: Temp/UnityLockfile while the first runs: {held}; second exit {second.code}; {second.first(TWICE)}"
        )

    def q6(self) -> None:
        broken = self.b / "Assets" / "YoseBroken.cs"
        broken.write_text("public class YoseBroken { COMPILE_ERROR }\n", encoding="utf-8")
        run = self.go("q6", self.b, *BATCH)
        marks = run.seen("error CS", "Scripts have compiler errors", "Aborting batchmode due to")
        self.say(f"Q6 compile failure: exit {run.code}; markers: {marks}")
        broken.unlink()
        broken.with_name("YoseBroken.cs.meta").unlink(missing_ok=True)

    def q7(self) -> None:
        doomed = self.start("q7killed", self.b, *BATCH)
        time.sleep(self.pause)
        self.kill(doomed)
        left = "yes" if (self.b / "Temp" / "UnityLockfile").exists() else "no"
        again = self.go("q7again", self.b, *BATCH)
        self.say(
            f"Q7 killed mid-run: Temp/UnityLockfile left behind: {left}; next run exit {again.code} in {again.secs}s; {again.first(TWICE)}"
        )

    def q8(self) -> None:
        home = self.a / "Assets" / "Editor" / "YoseFactory"
        home.mkdir(parents=True, exist_ok=True)
        shutil.copy(PROBE, home / PROBE.name)
        ready, png = self.work / "ready.json", self.work / "shot.png"
        run = self.go(
            "q8ready", self.a, *BATCH, "-executeMethod", "YoseFactory.Probe.Ready", "-yoseNonce", "confirm", "-yoseOut", str(ready)
        )
        wrote = ready.read_text(encoding="utf-8") if ready.is_file() else "nothing"
        self.say(f"Q8 probe: exit {run.code}; wrote: {wrote}")
        run = self.go("q8shot", self.a, "-batchmode", "-quit", "-executeMethod", "YoseFactory.Probe.Shot", "-yoseOut", str(png))
        size = png.stat().st_size if png.is_file() else 0
        device = run.first(re.compile(r"Metal|GfxDevice|graphics device"))
        self.say(f"Q8 screenshot (batch mode with graphics): exit {run.code}; png {size} bytes; {device}")

    def q9(self) -> None:
        xml = self.work / "editmode.xml"
        run = self.go("q9", self.a, "-batchmode", "-nographics", "-runTests", "-testPlatform", "EditMode", "-testResults", str(xml))
        head = re.search(r"<test-run[^>]*>", xml.read_text(encoding="utf-8", errors="replace")) if xml.is_file() else None
        counts = " ".join(re.findall(r'(?:total|passed|failed)="\d+"', head.group(0))) if head else "no result file"
        self.say(f"Q9 EditMode tests: exit {run.code} in {run.secs}s; {counts}")

    def q10(self) -> None:  # plain git only: `git lfs env` creates folders, and the project must stay untouched
        env = dict(os.environ)
        for name in subprocess.check_output(("git", "rev-parse", "--local-env-vars"), text=True).split():
            env.pop(name, None)

        def git(*args: str) -> str:
            done = subprocess.run(("git", "-C", str(self.project), *args), env=env, check=False, capture_output=True, text=True)
            return done.stdout.strip() if done.returncode == 0 else ""

        store = git("rev-parse", "--path-format=absolute", "--git-common-dir")
        if not store:
            self.say("Q10 LFS store: the project is not in a git repository")
            return
        lfs = Path(store) / "lfs"
        size = sum(f.stat().st_size for f in lfs.rglob("*") if f.is_file()) // (1024 * 1024) if lfs.is_dir() else 0
        version = git("lfs", "version") or "git-lfs not installed"
        self.say(f"Q10 LFS store: {lfs} ({size} MB, shared by every worktree; lfs.storage: '{git('config', 'lfs.storage')}'); {version}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="confirm.py", description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("project", help="the Unity project folder (the one holding ProjectSettings)")
    project = Path(parser.parse_args(argv).project).resolve()
    try:
        text = (project / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8")
    except OSError:
        sys.stderr.write(f"{project} is not a Unity project (no ProjectSettings/ProjectVersion.txt)\n")
        return 2
    found = re.search(r"^m_EditorVersion:\s*(\S+)", text, re.MULTILINE)
    version = found.group(1) if found else "unknown"
    unity = Path(os.environ.get("YOSE_UNITY") or f"/Applications/Unity/Hub/Editor/{version}/Unity.app/Contents/MacOS/Unity")
    if not unity.is_file():
        sys.stderr.write(f"no Editor at {unity} (set YOSE_UNITY, or install {version})\n")
        return 2
    base = Path(os.environ.get("YOSE_CONFIRM_DIR") or Path.home() / ".cache" / "yose-unity-confirm")
    work = base / time.strftime("%Y%m%d-%H%M%S")
    work.mkdir(parents=True)
    confirm = Confirm(project, unity, work)
    sys.stdout.write(f"working in {work} (the project at {project} is only read)\n")
    confirm.q1_q2(version)
    only = os.environ.get("YOSE_CONFIRM_ONLY", "").split()
    for number in range(3, 11):
        if not only or str(number) in only:
            getattr(confirm, f"q{number}")()
    sys.stdout.write(f"Logs are kept as evidence. Delete them when done: rm -rf '{work}'\nPaste back: {work / 'answers.txt'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
