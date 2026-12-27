"""`extends`: a file inherits base files by relative path; tables merge, lists concatenate and dedupe, scalars override."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from layered_config import ConfigLayers, Loaded, Refused, Source


class Reason(StrEnum):
    TOML = "toml"
    TYPE = "type"
    EXTENDS = "extends"
    UNKNOWN_KEY = "unknown_key"


class Gate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    steps: list[str] = []
    name: str = "x"
    limits: dict[str, int] = {}


LAYERS = ConfigLayers(Gate, toml=Reason.TOML, default=Reason.TYPE, by_error={"extra_forbidden": Reason.UNKNOWN_KEY}, extends=Reason.EXTENDS)
HOME = Path("/home/someone")


def write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_a_repo_file_extends_a_base_file_by_relative_path(tmp_path: Path) -> None:
    write(tmp_path, "shared/base.toml", 'name = "base"\nsteps = ["lint", "test"]\n[limits]\na = 1\nb = 2\n')
    top = write(tmp_path, "repo.toml", 'extends = "shared/base.toml"\nsteps = ["test", "docs"]\n[limits]\nb = 3\n')
    found = LAYERS.load_file(top, None, HOME)
    assert isinstance(found, Loaded), found
    assert found.value == Gate(name="base", steps=["lint", "test", "docs"], limits={"a": 1, "b": 3})


def test_source_of_names_the_origin_file_of_each_key(tmp_path: Path) -> None:
    base = write(tmp_path, "base.toml", 'name = "base"\n[limits]\na = 1\n')
    top = write(tmp_path, "repo.toml", 'extends = "base.toml"\n[limits]\nb = 2\n')
    found = LAYERS.load_file(top, {"steps": ["f"]}, HOME)
    assert isinstance(found, Loaded), found
    assert found.origin_of("name") == base
    assert found.origin_of("limits.a") == base
    assert found.origin_of("limits.b") == top
    assert found.origin_of("steps") is None
    assert found.source_of("name") is Source.FILE
    assert found.source_of("steps") is Source.FLAG


def test_a_list_of_bases_merges_in_order_and_the_file_wins(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", 'name = "a"\nsteps = ["1"]\n')
    write(tmp_path, "b.toml", 'name = "b"\nsteps = ["2", "1"]\n')
    top = write(tmp_path, "repo.toml", 'extends = ["a.toml", "b.toml"]\n')
    found = LAYERS.load_file(top, None, HOME)
    assert isinstance(found, Loaded), found
    assert found.value == Gate(name="b", steps=["1", "2"])


def test_bases_resolve_against_the_extending_files_directory(tmp_path: Path) -> None:
    write(tmp_path, "up/deep.toml", 'name = "deep"\n')
    write(tmp_path, "up/mid.toml", 'extends = "deep.toml"\n')
    top = write(tmp_path, "repo/repo.toml", 'extends = "../up/mid.toml"\n')
    found = LAYERS.load_file(top, None, HOME)
    assert isinstance(found, Loaded), found
    assert found.value.name == "deep"


def test_a_cycle_is_refused_with_the_chain(tmp_path: Path) -> None:
    a = write(tmp_path, "a.toml", 'extends = "b.toml"\n')
    b = write(tmp_path, "b.toml", 'extends = "a.toml"\n')
    found = LAYERS.load_file(a, None, HOME)
    assert isinstance(found, Refused), found
    assert found.reason is Reason.EXTENDS
    assert found.detail.endswith(f"cycle: {a} -> {b} -> {a}")


def test_depth_is_refused_with_the_chain(tmp_path: Path) -> None:
    for index in range(12):
        write(tmp_path, f"f{index}.toml", f'extends = "f{index + 1}.toml"\n')
    write(tmp_path, "f12.toml", "")
    found = LAYERS.load_file(tmp_path / "f0.toml", None, HOME)
    assert isinstance(found, Refused), found
    assert found.reason is Reason.EXTENDS
    assert "too deep" in found.detail
    assert "f0.toml -> " in found.detail


def test_a_missing_base_is_refused_naming_the_chain(tmp_path: Path) -> None:
    top = write(tmp_path, "repo.toml", 'extends = "gone.toml"\n')
    found = LAYERS.load_file(top, None, HOME)
    assert isinstance(found, Refused), found
    assert found.reason is Reason.EXTENDS
    assert f"{top} -> {tmp_path / 'gone.toml'}" in found.detail


def test_a_bad_extends_value_is_refused(tmp_path: Path) -> None:
    found = LAYERS.load_file(write(tmp_path, "repo.toml", "extends = 3\n"), None, HOME)
    assert isinstance(found, Refused), found
    assert found.reason is Reason.EXTENDS


def test_toml_error_in_a_base_names_the_file(tmp_path: Path) -> None:
    bad = write(tmp_path, "base.toml", "name = \n")
    found = LAYERS.load_file(write(tmp_path, "repo.toml", 'extends = "base.toml"\n'), None, HOME)
    assert isinstance(found, Refused), found
    assert found.reason is Reason.TOML
    assert str(bad) in found.detail


def test_without_an_extends_reason_the_default_reason_is_used(tmp_path: Path) -> None:
    plain = ConfigLayers(Gate, toml=Reason.TOML, default=Reason.TYPE)
    found = plain.load_file(write(tmp_path, "repo.toml", 'extends = "gone.toml"\n'), None, HOME)
    assert isinstance(found, Refused), found
    assert found.reason is Reason.TYPE
