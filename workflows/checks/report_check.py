"""report_check <base commit> <max words> <report>: print each problem with the report, one per line; exit 1 if there is any.

Cited files are read from the base commit, not from the slot, so a file the investigator made (the report included) cannot be evidence.
"""
# ruff: noqa: INP001 (a script beside the shell checks, not a package)

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

SECTIONS = ("Answer", "Evidence", "Guesses", "Proposed tickets", "Not checked")
STATUSES = ("Answered:", "Partly:", "Unanswered:")
CITATION = re.compile(r"(?<![\w./-])([\w./-]*[A-Za-z][\w./-]*):(\d+)(?:-(\d+))?(?![\w-])")
QUOTED = re.compile(r"`([^`]+)`")
TITLE_MAX, SLACK, SPAN_MAX, FRAGMENT_MIN, EVIDENCE_MIN = 70, 3, 40, 6, 2


def split(text: str) -> tuple[list[str], dict[str, list[str]]]:
    """The headings in order, and the lines under each (fenced code is never a heading)."""
    headings: list[str] = []
    bodies: dict[str, list[str]] = {}
    fenced = False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and re.match(r"#{1,6} ", line):
            headings.append(line.rstrip())
            bodies[headings[-1]] = []
        elif headings:
            bodies[headings[-1]].append(line)
    return headings, bodies


def bullets(lines: list[str]) -> list[str]:
    found: list[str] = []
    for line in lines:
        if re.match(r"[-*] ", line):
            found.append(line[2:])
        elif found and line.strip():
            found[-1] += " " + line.strip()
    return found


def is_none(lines: list[str]) -> bool:
    return " ".join(lines).strip().strip(".").lower() == "none"


def at_base(base: str, path: str, cache: dict[str, list[str] | None]) -> list[str] | None:
    if path not in cache:
        shown = subprocess.run(("git", "show", f"{base}:{path}"), check=False, capture_output=True)
        cache[path] = shown.stdout.decode("utf-8", "replace").splitlines() if shown.returncode == 0 else None
    return cache[path]


def parse(bullet: str) -> tuple[list[tuple[str, str, str | None]], list[str], int]:
    """A bullet's citations, its quoted fragments, and how many commands it shows."""
    spans = [s.strip() for s in QUOTED.findall(bullet)]
    cites = [m.groups() for m in CITATION.finditer(QUOTED.sub(" ", bullet))] + [m.groups() for s in spans if (m := CITATION.fullmatch(s))]
    fragments: list[str] = []
    after_command = False
    for span in spans:
        if not span.startswith("$ ") and not CITATION.fullmatch(span) and not after_command:  # after a command: the line it printed
            fragments.append(span)
        after_command = span.startswith("$ ")
    return cites, fragments, sum(s.startswith("$ ") for s in spans)


def check_bullet(number: int, bullet: str, base: str, cache: dict[str, list[str] | None]) -> tuple[list[str], bool]:
    """Problems with one evidence bullet, and whether it cites a file."""
    cites, fragments, commands = parse(bullet)
    where = f"evidence bullet {number}"
    if not cites:
        nothing = f"{where}: cites nothing; add path:line and a quoted fragment, or `$ command` and the line it printed"
        return ([] if commands else [nothing]), False
    if not fragments:
        return [f"{where}: has a citation and no quoted fragment in backticks copied from that place"], True
    problems = [
        f"{where}: `{f}` is too short to show anything; quote {FRAGMENT_MIN} characters or more" for f in fragments if len(f) < FRAGMENT_MIN
    ]
    seen: set[str] = set()
    for path, first, last in cites:
        cite = f"{path}:{first}" + (f"-{last}" if last else "")
        start, end = int(first), int(last or first)
        lines = at_base(base, path, cache)
        if lines is None:
            problems.append(f"{where}: {cite}: no such file at the base commit (cite only files that were there before you started)")
        elif not 1 <= start <= end <= len(lines):
            problems.append(f"{where}: {cite}: the file has {len(lines)} lines")
        elif end - start >= SPAN_MAX:
            problems.append(f"{where}: {cite}: cite at most {SPAN_MAX} lines")
        else:
            window = "\n".join(lines[max(0, start - 1 - SLACK) : end + SLACK])
            here = {f for f in fragments if f in window}
            seen |= here
            if not here:
                problems.append(f"{where}: {cite}: no quoted fragment of this bullet is within {SLACK} lines of it; copy the text exactly")
    if not problems:
        problems = [f"{where}: `{f}` is not at any place the bullet cites; quote only what is there" for f in fragments if f not in seen]
    return problems, True


def check(text: str, base: str, max_words: int) -> list[str]:
    headings, bodies = split(text)
    wanted = ["# <title>", *(f"## {s}" for s in SECTIONS)]
    if len(headings) != len(wanted) or not headings[0].startswith("# ") or headings[1:] != wanted[1:] or not text.startswith("# "):
        return [f"the headings must be, in order from the first line: {' | '.join(wanted)}; found: {' | '.join(headings) or 'none'}"]
    problems: list[str] = []
    body = {section: bodies[f"## {section}"] for section in SECTIONS}
    if len(headings[0]) - 2 > TITLE_MAX:
        problems.append(f"the title is {len(headings[0]) - 2} characters; at most {TITLE_MAX}")
    words = len(text.split())
    if words > max_words:
        problems.append(f"the report is {words} words; at most {max_words}")
    answer = " ".join(body["Answer"]).split()
    status = answer[0] if answer else ""
    if status not in STATUSES:
        problems.append(f"the first word under ## Answer must be one of {' '.join(STATUSES)}; found: {status or 'nothing'}")
    elif len(answer) < 2:
        problems.append("## Answer has a status and no answer")
    unanswered = status == "Unanswered:"
    problems += [f'## {section} is empty; write what applies or "none"' for section in SECTIONS[1:] if not " ".join(body[section]).strip()]
    cache: dict[str, list[str] | None] = {}
    cited = 0
    for number, bullet in enumerate(bullets(body["Evidence"]), 1):
        found, has_file = check_bullet(number, bullet, base, cache)
        problems += found
        cited += has_file
    if not unanswered and cited < EVIDENCE_MIN:
        problems.append(
            f"## Evidence needs {EVIDENCE_MIN} or more bullets that cite path:line unless the answer is Unanswered:; found {cited}"
        )
    if not unanswered and (is_none(body["Proposed tickets"]) or not bullets(body["Proposed tickets"])):
        problems.append('## Proposed tickets needs at least one bullet; "none" is allowed only when the answer is Unanswered:')
    return problems


def main(argv: list[str]) -> int:
    problems = check(Path(argv[3]).read_text(encoding="utf-8", errors="replace"), argv[1], int(argv[2]))
    sys.stdout.write("\n".join(problems) + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
