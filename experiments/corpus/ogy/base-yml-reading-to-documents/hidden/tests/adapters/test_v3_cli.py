"""Explicit repository selection at the v3 command surface (ogy-ciho)."""

import json
import os
import pickle
import re
from collections import Counter
from copy import deepcopy
from functools import cache
from io import BytesIO
from pathlib import Path
from shutil import copytree
from stat import S_IFMT
from types import MappingProxyType

import any_yaml
import pytest
from git_porcelain import run_git
from tests.conftest import commit, init_repo
from tests.v3_records import copy_frozen_fixture

from ogy.adapters import cli_check, cli_show, verb_run
from ogy.adapters.cli import run
from ogy.check.checks import check
from ogy.storage import snapshot as snapshot_module
from ogy.storage.documents import read_context
from ogy.storage.path_inspection import stray_files
from ogy.storage.snapshot import load, working_paths

PROJECT = Path(__file__).parents[2]
FIXTURES = sorted((PROJECT / "tests/fixtures/v3").iterdir())
T1 = PROJECT / "evals/T1-capture/sol/entries"
GOLDENS = PROJECT / "tests/golden/v3"
FROZEN = [
    *(path.name for path in FIXTURES),
    "t1",
    *(f"overlay/{path.stem}" for path in sorted((PROJECT / "tests/fixtures/v3/gap-decisions").glob("*.yml"))),
]


def normalize_display_fingerprint(text: str) -> str:
    """The display hash binds the resolved revision; card bytes stay frozen across fixture commits."""
    return re.sub(r"(Display fingerprint: )[a-f0-9]{64}", r"\1@DISPLAY@", text)


def snapshot_content(snapshot):
    stream = BytesIO()
    encoder = pickle.Pickler(stream)
    encoder.dispatch_table = {MappingProxyType: lambda value: (dict, (dict(value),))}
    encoder.dump(snapshot)
    return stream.getvalue()


def frozen_cli_commands(root: Path) -> list[list[str]]:
    identities = set()
    for path in sorted(root.rglob("*.yml")):
        data = any_yaml.load_plain(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("kind"), str) and isinstance(data.get("id"), str):
            identities.add(f"{data['kind']}/{data['id']}")
    return [
        ["check"],
        *(["check", "--ready", address] for address in sorted(identities) if address.startswith("flow/")),
        *(["show", address] for address in sorted(identities)),
    ]


def frozen_readers(monkeypatch):
    """Share a loaded snapshot; cold copies plus disk assertions guard every command."""
    parsed = cache(verb_run.load)
    monkeypatch.setattr(verb_run, "load", lambda *args, **kwargs: deepcopy(parsed(*args, **kwargs)))
    return parsed


def fixture_content(root: Path) -> dict[Path, tuple[int, bytes | str | None]]:
    content = {}
    for path in root.rglob("*"):
        kind = S_IFMT(path.lstat().st_mode)
        value = str(path.readlink()) if path.is_symlink() else path.read_bytes() if path.is_file() else None
        content[path.relative_to(root)] = (kind, value)
    return content


@pytest.mark.parametrize("fixture", FROZEN)
def test_frozen_cli_output(git_repo, monkeypatch, capsys, fixture):
    """ogy-8uky: One golden per command fixes check/readiness/show bytes at working copy and a fixture commit."""
    source = T1 if fixture == "t1" else PROJECT / "tests/fixtures/v3" / fixture
    overlay = fixture.startswith("overlay/")
    if overlay:
        source = PROJECT / "tests/fixtures/v3/gap-decisions" / f"{Path(fixture).name}.yml"
    root = copy_frozen_fixture(source, git_repo / "fixture")
    disk_before = fixture_content(git_repo / "fixture")
    sha = commit(git_repo, "frozen v3 CLI fixture")
    monkeypatch.chdir(git_repo)
    cases = json.loads((GOLDENS / fixture).with_suffix(".json").read_text(encoding="utf-8"))
    assert [case["args"] for case in cases] == frozen_cli_commands(root)
    frozen_load = frozen_readers(monkeypatch)
    for revision in (".",) if overlay else (".", "HEAD"):
        snapshot = frozen_load(root, revision=revision, repository=None)
        before = snapshot_content(snapshot)
        for case in cases:
            argv = [*case["args"], str(root), "--rev", revision]
            code = run(argv)
            assert fixture_content(git_repo / "fixture") == disk_before, f"fixture content changed: {argv}"
            captured = capsys.readouterr()
            expected = "".join(case["stdout"])
            expected_err = case["stderr"]
            for marker, value in (
                ("@FIXTURE@", str(root)),
                ("@REPO@", str(git_repo)),
                ("@REV@", sha if revision == "HEAD" else "."),
                ("@REQUESTED@", " | requested revision: HEAD" if revision == "HEAD" else ""),
            ):
                expected = expected.replace(marker, value)
                expected_err = expected_err.replace(marker, value)
            assert (code, normalize_display_fingerprint(captured.out), captured.err) == (case["exit"], expected, expected_err), argv
        assert snapshot_content(snapshot) == before


@pytest.mark.parametrize("mutation", ["cold-show", "flow-only-check"])
def test_frozen_cli_detects_command_regressions(git_repo, monkeypatch, capsys, mutation):
    """ogy-pmla: Frozen bytes reject regressions hidden by warmed or identity-cached inputs."""
    module, name = (cli_show, "render") if mutation == "cold-show" else (cli_check, "body")
    original = getattr(module, name)

    def broken_show(snapshot, view, address, where):
        return None if snapshot.effective_view is None else original(snapshot, view, address, where)

    def broken_check(out, snapshot, ready):
        if not ready:
            return original(out, snapshot, ready)
        entries = snapshot.entries
        snapshot.entries = {key: value for key, value in entries.items() if key.startswith("flow/")}
        try:
            return original(out, snapshot, ready)
        finally:
            snapshot.entries = entries

    monkeypatch.setattr(module, name, broken_show if mutation == "cold-show" else broken_check)
    with pytest.raises(AssertionError):
        test_frozen_cli_output(git_repo, monkeypatch, capsys, "delegate-handled")


def test_frozen_readers_check_every_cold_command(monkeypatch, tmp_path):
    """ogy-pmla: Each command checks cold input and receives every derived mutation."""
    checker = cli_check.run_checks
    calls = []

    def recording(snapshot):
        calls.append(snapshot_content(snapshot))
        return checker(snapshot)

    monkeypatch.setattr(cli_check, "run_checks", recording)
    frozen_readers(monkeypatch)
    source = PROJECT / "tests/fixtures/v3/delegate-handled/entries"
    root = copy_frozen_fixture(source, tmp_path / "private")
    loader = verb_run.load

    def private_load(path, **kwargs):
        assert path == root and path != source
        return loader(path, **kwargs)

    monkeypatch.setattr(verb_run, "load", private_load)
    first = verb_run.load(root, revision=".", repository=None)
    second = verb_run.load(root, revision=".", repository=None)
    assert first is not second
    assert first.effective_view is second.effective_view is None
    expected = cli_check.run_checks(first)
    assert cli_check.run_checks(second) == expected
    assert len(calls) == 2
    assert first.effective_view is not None and second.effective_view is not None
    assert first.answer_source is not None and second.answer_source is not None
    cli_check.run_checks(first)
    assert len(calls) == 3
    first.entries = {key: value for key, value in first.entries.items() if key.startswith("flow/")}
    assert cli_check.run_checks(first) == checker(deepcopy(first))
    assert len(calls) == 4
    cold = verb_run.load(root, revision=".", repository=None)
    assert cold.effective_view is cold.answer_source is None
    assert len(cold.entries) > len(first.entries)


def test_frozen_cli_detects_checker_mutation_after_findings(git_repo, monkeypatch, capsys):
    """ogy-pmla: Readiness sees checker side effects even when findings are unchanged."""
    checker = cli_check.run_checks
    calls = []

    def broken(snapshot):
        findings = checker(snapshot)
        calls.append(snapshot)
        if len(calls) > 1 and snapshot.effective_view is not None:
            snapshot.entries = {key: value for key, value in snapshot.entries.items() if not key.startswith("flow/")}
        return findings

    monkeypatch.setattr(cli_check, "run_checks", broken)
    with pytest.raises(AssertionError):
        test_frozen_cli_output(git_repo, monkeypatch, capsys, "delegate-handled")


@pytest.mark.parametrize("mutation", ["delete", "directory", "symlink", "replace-directory"])
def test_frozen_cli_detects_checker_deleting_flow_on_disk(git_repo, monkeypatch, capsys, mutation):
    """ogy-fslp: Shared loading must not hide a checker deleting working-copy input."""
    checker = cli_check.run_checks
    deleted = []

    def broken(snapshot):
        findings = checker(snapshot)
        if not deleted:
            path = git_repo / "fixture/entries/removed.yml"
            if mutation == "delete":
                path = next((git_repo / "fixture/entries/flow").glob("*.yml"))
                path.unlink()
            elif mutation == "directory":
                path.mkdir()
            elif mutation == "symlink":
                path.symlink_to("missing")
            else:
                path = git_repo / "fixture/entries/empty"
                path.rmdir()
                path.symlink_to("missing", target_is_directory=True)
            deleted.append(path)
        return findings

    monkeypatch.setattr(cli_check, "run_checks", broken)
    if mutation == "replace-directory":
        original_copy = copy_frozen_fixture

        def with_empty(source, destination):
            root = original_copy(source, destination)
            (root / "empty").mkdir()
            return root

        monkeypatch.setattr("tests.adapters.test_v3_cli.copy_frozen_fixture", with_empty)
    with pytest.raises(AssertionError, match="fixture content changed"):
        test_frozen_cli_output(git_repo, monkeypatch, capsys, "delegate-handled")
    assert deleted


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("revision", [".", "HEAD"])
@pytest.mark.parametrize("command", [["check"], ["show", "area/constitution"], ["put", "--preview"]])
def test_repository_selection_from_unrelated_cwd(selected_repo, tmp_path, monkeypatch, capsys, *, before, revision, command):
    """Given an unrelated cwd, every reader accepts --repo on either side of its command."""
    repo, sha = selected_repo
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    batch = elsewhere / "batch.json"
    batch.write_text("[]")
    monkeypatch.chdir(elsewhere)
    flags = ["--repo", str(repo), "--rev", revision]
    argv = [*command, "entries"]
    if command[0] == "put":
        argv.extend(["--file", str(batch)])
    assert run([*flags, *argv] if before else [*argv, *flags]) == 0
    output = capsys.readouterr().out
    assert output.startswith(f"# snapshot: {sha if revision == 'HEAD' else '.'} | format: ogy-v3\n")


@pytest.mark.parametrize(
    "directory", [*FIXTURES, *sorted((PROJECT / "tests/fixtures/v3/gap-decisions").glob("*.yml")), T1], ids=lambda path: path.name
)
def test_repository_selection_preserves_fixture_bytes(directory, tmp_path, monkeypatch, capsys):
    """Given every frozen fixture, explicit selection preserves check/readiness bytes and exits."""
    init_repo(tmp_path)
    directory = copy_frozen_fixture(directory, tmp_path / "fixture")
    snapshot = load(directory)
    selections = [[], *(["--ready", address] for address in sorted(snapshot.entries) if address.startswith("flow/"))]
    if len(selections) == 1:
        selections.append(["--ready", "flow/launch"])
    for selection in selections:
        monkeypatch.chdir(directory)
        expected = run(["check", ".", *selection])
        expected_output = capsys.readouterr()
        monkeypatch.chdir(tmp_path)
        assert run(["check", ".", "--repo", str(directory), *selection]) == expected
        assert capsys.readouterr() == expected_output


def test_explicit_repository_resolves_symlink_and_uses_nested_repository(selected_repo, tmp_path, monkeypatch, capsys):
    """Given a link to a nested repository, resolve it explicitly and read that repository's commit."""
    outer, _ = selected_repo
    nested = outer / "nested"
    nested.mkdir()
    init_repo(nested)
    entry = nested / "entries/area/nested.yml"
    entry.parent.mkdir(parents=True)
    entry.write_text("kind: area\nid: nested\narea: nested\n")
    sha = commit(nested, "nested v3 repository")
    alias = tmp_path / "alias"
    alias.symlink_to(nested, target_is_directory=True)
    monkeypatch.chdir(outer)
    assert run(["show", "area/nested", "--repo", str(alias), "--rev", "HEAD"]) == 0
    assert capsys.readouterr().out.startswith(f"# snapshot: {sha} | format: ogy-v3\n")
    assert run(["show", "area/constitution", "--repo", str(nested), "--rev", "HEAD"]) == 4
    capsys.readouterr()


def test_selected_revision_ignores_checkout_symlink_target(selected_repo, tmp_path, monkeypatch, capsys):
    """Given checkout entries redirected outside, --rev reads the selected repository's saved blobs."""
    repo, sha = selected_repo
    saved = repo / "entries"
    saved.rename(repo / "saved-entries")
    outside = tmp_path.with_name(tmp_path.name + "-outside")
    outside.mkdir()
    init_repo(outside)
    (outside / "unrelated.txt").write_text("Unrelated repository.\n")
    commit(outside, "outside")
    saved.symlink_to(outside, target_is_directory=True)
    monkeypatch.chdir(outside)
    assert run(["show", "area/constitution", "entries", "--repo", str(repo), "--rev", "HEAD"]) == 0
    assert capsys.readouterr().out.startswith(f"# snapshot: {sha} | format: ogy-v3\n")
    assert run(["check", str(outside), "--repo", str(repo), "--rev", "HEAD"]) == 2
    assert "snapshot target outside repository" in capsys.readouterr().err
    commit(repo, "saved directory is a symlink")
    assert run(["check", "entries", "--repo", str(repo), "--rev", "HEAD"]) == 3
    assert "snapshot directory entries is not a tree (mode 120000)" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["missing", "file", "non-repository"])
def test_invalid_repository_is_refused(tmp_path, monkeypatch, capsys, kind):
    """Given a missing path, file or non-repository, refuse clearly with the integrity exit."""
    target = tmp_path / kind
    if kind == "file":
        target.write_text("Not a directory.\n")
    elif kind == "non-repository":
        target.mkdir()
    monkeypatch.chdir(tmp_path)
    assert run(["check", ".", "--repo", str(target)]) == 3
    output = capsys.readouterr().err
    assert "repository unavailable:" in output and str(target) in output


@pytest.mark.parametrize("command", [["check"], ["show", "area/constitution"], ["put"]])
def test_repository_flag_help_and_strict_parsing(command, capsys):
    """Given each command, help exposes --repo and unknown flags still fail argument parsing."""
    assert run([*command, "--help"]) == 0
    assert "--repo" in capsys.readouterr().out
    assert run([*(command or ["check"]), ".", "--preview", "--file", "batch.json", "--nonexistent"]) == 2
    assert "unrecognized arguments:" in capsys.readouterr().err


def test_frozen_t1_counts_are_unchanged(tmp_path):
    """Given explicit repository selection, frozen T1 keeps all six built acceptance counts."""
    init_repo(tmp_path)
    counts = Counter(finding.check for finding in check(load(Path(), repository=copy_frozen_fixture(T1, tmp_path / "fixture"))))
    assert {key: counts[key] for key in ("C4a", "C4b", "C5d", "C5f", "C6a", "C8a")} == {
        "C4a": 14,
        "C4b": 17,
        "C5d": 12,
        "C5f": 2,
        "C6a": 1,
        "C8a": 5,
    }


@pytest.mark.parametrize("revision", [".", "HEAD"])
@pytest.mark.parametrize("spelling", ["absolute", "parent"])
def test_selected_repository_refuses_outside_target(selected_repo, tmp_path, capsys, revision, spelling):
    """ogy-ciho: An absolute or parent escape cannot select an outside snapshot."""
    repo, _ = selected_repo
    outside = tmp_path.with_name(tmp_path.name + "-outside")
    copytree(PROJECT / "tests/fixtures/v3/pet-shop/entries", outside)
    directory = str(outside) if spelling == "absolute" else f"../{outside.name}"
    assert run(["show", "flow/launch", directory, "--repo", str(repo), "--rev", revision]) == (3 if revision == "." else 2)
    assert "outside repository" in capsys.readouterr().err


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("target", ["directory", "yaml", "base"])
def test_working_snapshot_refuses_external_symlinks(selected_repo, tmp_path, monkeypatch, capsys, *, explicit, target):
    """ogy-ciho: No working snapshot reads linked directories, entries or context outside its repository."""
    repo, _ = selected_repo
    outside = tmp_path.with_name(tmp_path.name + "-outside")
    copytree(PROJECT / "tests/fixtures/v3/pet-shop/entries", outside)
    entries = repo / "entries"
    if target == "directory":
        entries.rename(repo / "saved")
        entries.symlink_to(outside, target_is_directory=True)
    elif target == "yaml":
        (entries / "area/constitution.yml").unlink()
        (entries / "area/constitution.yml").symlink_to(outside / "area/shop.yml")
    else:
        context = outside / "context.yml"
        context.write_text("format: ogy-v3\nconstitution: area/constitution\n")
        (repo / "base.yml").symlink_to(context)
    monkeypatch.chdir(repo)
    flags = ["--repo", str(repo)] if explicit else []
    assert run(["check", "entries", *flags]) == 3
    assert "outside repository" in capsys.readouterr().err


def main_working_files(root, revision, snapshot, *, bootstrap=False):
    """Frozen origin/main working-copy rules: rglob selection, then read every selected path."""
    assert revision == "." and not bootstrap
    base = root.parent / "base.yml"
    paths = set(root.rglob("*.yml"))
    if base.exists():
        paths.add(base)
    files = {path: path.read_bytes() for path in paths}
    snapshot.context = read_context(files.pop(base, None), revision)
    snapshot.stray_files = stray_files(root, root.parent)  # what the base holds beside entries is not a selection rule: the real reader's
    return files


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("oddity", ["ordinary", "yaml-directory", "yaml-directory-link", "hidden-yaml", "nested-yaml", "external-yaml"])
def test_working_walk_matches_main_selection(git_repo, tmp_path, monkeypatch, capsys, *, explicit, oddity):
    """ogy-ciho: Given odd paths, preserve main's selection and exits except for external YAML containment."""
    entries = git_repo / "entries"
    area = entries / "area"
    area.mkdir(parents=True)
    (area / "constitution.yml").write_text("kind: area\nid: constitution\narea: constitution\n")
    (git_repo / "base.yml").write_text("format: ogy-v3\nconstitution: area/constitution\n")
    (entries / "nested/deeper").mkdir(parents=True)
    for name in ("notes.md", ".hidden", "nested/deeper/ignored.yaml"):
        (entries / name).write_text("not an entry")
    outside = tmp_path.with_name(tmp_path.name + "-outside.yml")
    outside.write_text("kind: area\nid: outside\narea: outside\n")
    (entries / "readme.md").symlink_to(outside)
    (entries / "internal.txt").symlink_to(area / "constitution.yml")
    (entries / "dangling.txt").symlink_to(git_repo / "missing")
    (git_repo / "linked.yml").write_text("kind: area\nid: linked\narea: linked\n")
    (area / "linked.yml").symlink_to(git_repo / "linked.yml")
    (entries / "alias").symlink_to(area, target_is_directory=True)
    outside_directory = tmp_path.with_name(tmp_path.name + "-directory")
    outside_directory.mkdir()
    (outside_directory / "ignored.yml").write_text("not an entry")
    (entries / "external-directory").symlink_to(outside_directory, target_is_directory=True)
    if oddity == "yaml-directory":
        (entries / "bad.yml").mkdir()
    elif oddity == "yaml-directory-link":
        (entries / "bad.yml").symlink_to(area, target_is_directory=True)
    elif oddity == "hidden-yaml":
        (entries / ".hidden.yml").write_text("not an entry")
    elif oddity == "nested-yaml":
        (entries / "nested/deeper/entry.yml").write_text("not an entry")
    elif oddity == "external-yaml":
        (area / "outside.yml").symlink_to(outside)
    assert working_paths(entries, git_repo) == set(entries.rglob("*.yml"))
    monkeypatch.chdir(git_repo)
    argv = ["check", "entries", "--rev", ".", *(["--repo", str(git_repo)] if explicit else [])]
    with monkeypatch.context() as main:
        main.setattr(snapshot_module, "snapshot_files", main_working_files)
        expected = run(argv)
        expected_output = capsys.readouterr()
    assert expected == (0 if oddity in {"ordinary", "external-yaml"} else 3)
    assert run(argv) == (3 if oddity == "external-yaml" else expected)
    actual_output = capsys.readouterr()
    if oddity == "external-yaml":
        assert "outside repository" in actual_output.err
    else:
        assert actual_output == expected_output


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["check"], 2),
        (["check", "."], 0),
        (["check", ".", "extra"], 2),
        (["check", "--rev", "HEAD", "."], 0),
        (["--rev", "HEAD", "check", "."], 0),
        (["show"], 2),
        (["show", "flow/launch"], 0),
        (["show", "flow/launch", ".", "extra"], 2),
        (["show", "--rev", "HEAD", "flow/launch", "."], 0),
        (["--rev", "HEAD", "show", "flow/launch", "."], 0),
        (["--rev", "HEAD", "show", "--", "--repo", "."], 4),
        (["put", "--preview", "--file", "/dev/null"], 2),
        (["put", ".", "--preview", "--file", "/dev/null"], 3),
        (["put", ".", "extra", "--preview", "--file", "/dev/null"], 2),
        (["put", "--rev", "HEAD", ".", "--file", "/dev/null", "--preview"], 3),
        (["--rev", "HEAD", "put", ".", "--preview", "--file", "/dev/null"], 3),
    ],
)
def test_without_repository_argument_parsing_matches_main(argv, expected, monkeypatch, git_repo):
    """ogy-ciho: Missing directories and extra arguments are usage errors; the shared flags stand before or after the command."""
    root = copytree(PROJECT / "tests/fixtures/v3/pet-shop/entries", git_repo / "entries")
    commit(git_repo, "argument parsing fixture")
    monkeypatch.chdir(root)
    assert run(argv) == expected


@pytest.mark.parametrize("revision", [".", "HEAD"])
def test_bare_repository_is_refused(selected_repo, tmp_path, capsys, revision):
    """ogy-ciho: --repo requires a work tree, including for historical reads."""
    repo, _ = selected_repo
    bare = tmp_path.with_name(tmp_path.name + "-bare.git")
    run_git(tmp_path, "clone", "--bare", str(repo), str(bare), ambient=os.environ)
    assert run(["check", ".", "--repo", str(bare), "--rev", revision]) == 3
    assert "must be run in a work tree" in capsys.readouterr().err
