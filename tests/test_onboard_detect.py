"""Onboarding reads a repository and names its install, build and test commands without running anything."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from yosefactory.onboard.detect import detect, override
from yosefactory.onboard.measure import instrument, pick_canaries
from yosefactory.onboard.model import Command, Verdict
from yosefactory.onboard.report import settings

if TYPE_CHECKING:
    from pathlib import Path


def _repo(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _everything(_: str) -> str:
    return "/usr/bin/tool"


CASES = [
    ({"go.mod": "module x\n"}, "go", "go mod download", "go build ./...", "go test ./..."),
    ({"Cargo.toml": "[package]\n", "Cargo.lock": ""}, "rust", "cargo fetch", "cargo build --all-targets", "cargo test --workspace"),
    ({"pyproject.toml": "[project]\nname='x'\n", "uv.lock": ""}, "python", "uv sync", "", "uv run pytest"),
    ({"pyproject.toml": "[project]\nname='x'\n", "poetry.lock": ""}, "python", "poetry install", "", "poetry run pytest"),
    (
        {"package.json": json.dumps({"scripts": {"test": "tsc && vitest run", "build": "tsc"}}), "pnpm-lock.yaml": ""},
        "node",
        "pnpm install --frozen-lockfile",
        "pnpm run build",
        "pnpm test",
    ),
    ({"package.json": json.dumps({"scripts": {"test": "jest"}}), "package-lock.json": "{}"}, "node", "npm ci", "", "npm test"),
    ({"pom.xml": "<project/>"}, "java", "", "mvn -B -q -DskipTests package", "mvn -B test"),
    ({"build.gradle.kts": "", "gradlew": ""}, "java", "", "./gradlew assemble --console=plain", "./gradlew test --console=plain"),
    ({"Gemfile": "", "Gemfile.lock": "", "Rakefile": ""}, "ruby", "bundle install", "", "bundle exec rake"),
    (
        {"composer.json": "{}", "composer.lock": "", "phpunit.xml.dist": ""},
        "php",
        "composer install --no-interaction",
        "",
        "vendor/bin/phpunit",
    ),
    ({"mix.exs": ""}, "elixir", "mix deps.get", "", "mix test"),
    ({"app.sln": ""}, "dotnet", "dotnet restore", "dotnet build --no-restore", "dotnet test --no-build"),
]


@pytest.mark.parametrize("case", CASES, ids=[c[4] for c in CASES])
def test_each_kind_of_project_gets_its_usual_commands(tmp_path: Path, case: tuple[dict[str, str], str, str, str, str]) -> None:
    files, kind, install, build, test = case
    found = detect(_repo(tmp_path, files), which=_everything)
    assert found.kinds == (kind,)
    assert " && ".join(c.text for c in found.install) == install
    assert (found.build.text if found.build else "") == build
    assert found.test is not None
    assert found.test.text == test
    assert found.missing_tools == ()


def test_a_python_project_without_a_lock_installs_its_test_extras_into_a_fresh_virtualenv_and_is_flagged(tmp_path: Path) -> None:
    pyproject = (
        "[project]\nname='x'\n[project.optional-dependencies]\ntest=['pytest']\ndocs=['sphinx']\n[dependency-groups]\ndev=['ruff']\n"
    )
    found = detect(_repo(tmp_path, {"pyproject.toml": pyproject, "requirements-dev.txt": ""}), which=_everything)
    assert [c.text for c in found.install] == [
        "uv venv .venv",
        "uv pip install --python .venv pytest -e '.[test]' --group dev -r requirements-dev.txt",
    ]
    assert found.test is not None
    assert found.test.argv == (".venv/bin/python", "-m", "pytest")
    assert not found.locked


def test_the_repositorys_own_recipe_wins_and_the_usual_command_stays_as_an_alternative(tmp_path: Path) -> None:
    files = {
        "justfile": "import '.config/shared.just'\n\nbootstrap:\n    uv sync\n",
        ".config/shared.just": "# gate\ncheck *args:\n    pytest\n\nx := 'not a recipe'\n",
        "pyproject.toml": "[project]\nname='x'\n",
        "uv.lock": 'name = "rust-just"\n',
    }
    found = detect(_repo(tmp_path, files), which=_everything)
    assert [c.argv for c in found.install] == [("uv", "run", "just", "bootstrap")]
    assert found.test is not None
    assert found.test.argv == ("uv", "run", "just", "check")
    assert "`check`" in found.test.source
    assert ("test", ("uv", "run", "pytest")) in [(phase, c.argv) for phase, c in found.others]


def test_a_makefile_prefers_test_over_check_and_ignores_variable_assignments(tmp_path: Path) -> None:
    found = detect(
        _repo(tmp_path, {"Makefile": "X := 1\ncheck: lint\ntest:\n\tgo test ./...\ninstall:\n\ttrue\n", "go.mod": ""}), which=_everything
    )
    assert found.test is not None
    assert found.test.argv == ("make", "test")
    assert [c.argv for c in found.install] == [("make", "install")]


def test_missing_programs_are_named_and_paths_made_by_the_install_are_not(tmp_path: Path) -> None:
    found = detect(_repo(tmp_path, {"pom.xml": "", "mvnw": ""}), which=lambda _: None)
    assert found.missing_tools == ()  # ./mvnw is in the checkout
    assert detect(_repo(tmp_path / "b", {"go.mod": ""}), which=lambda _: None).missing_tools == ("go",)
    assert detect(_repo(tmp_path / "c", {"requirements.txt": ""}), which=lambda name: None if name == "uv" else "/x").missing_tools == (
        "uv",
    )


def test_a_placeholder_npm_test_script_is_no_test_command(tmp_path: Path) -> None:
    package = {"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}
    assert detect(_repo(tmp_path, {"package.json": json.dumps(package)}), which=_everything).test is None


def test_what_ci_runs_is_shown_as_evidence(tmp_path: Path) -> None:
    workflow = (
        "jobs:\n  t:\n    steps:\n      - run: npm ci\n      - run: |\n          echo hi\n          npm test -- --coverage\n"
        "      - name: x\n        run: tox -e py\n"
    )
    found = detect(_repo(tmp_path, {".github/workflows/ci.yml": workflow}), which=_everything)
    assert found.ci == ("npm test -- --coverage", "tox -e py")


def test_a_folder_of_projects_and_a_unity_project_are_explained_not_guessed(tmp_path: Path) -> None:
    found = detect(_repo(tmp_path / "mono", {"api/go.mod": "", "web/package.json": "{}"}), which=_everything)
    assert found.test is None
    assert "api, web" in found.notes[0]
    unity = detect(_repo(tmp_path / "game", {"ProjectSettings/ProjectVersion.txt": "", "game.sln": ""}), which=_everything)
    assert unity.kinds == ("unity",)
    assert unity.test is None
    assert "slots" in unity.notes[0]


def test_a_command_given_by_hand_replaces_the_detected_one(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"go.mod": ""})
    found = override(detect(root, which=_everything), root, test="go test -race ./pkg", which=lambda _: None)
    assert found.test is not None
    assert found.test.argv == ("go", "test", "-race", "./pkg")
    assert found.test.runner == "go"
    assert ("test", ("go", "test", "./...")) in [(phase, c.argv) for phase, c in found.others]
    assert found.missing_tools == ("go",)


def test_test_commands_are_asked_for_a_per_test_report_where_that_is_known_to_work(tmp_path: Path) -> None:
    assert instrument(Command(("go", "test", "./..."), "", "go"), tmp_path) == ("go", "test", "-json", "./...")
    jest = instrument(Command(("npm", "test"), "", "jest"), tmp_path)
    assert jest == ("npm", "test", "--", "--json", f"--outputFile={tmp_path}/jest-1.json")
    assert instrument(Command(("pnpm", "test"), "", "vitest"), tmp_path)[2] == "--reporter=default"
    assert instrument(Command(("make", "test"), "", "go"), tmp_path) == ("make", "test")
    assert instrument(Command(("npm", "test"), ""), tmp_path) == ("npm", "test")


def test_canaries_are_source_files_never_tests_and_the_same_ones_each_time(tmp_path: Path) -> None:
    names = ("src/a.py", "src/b.py", "tests/test_a.py", "src/__init__.py", "docs/conf.py", "src/tiny.py", "src/c.go", "conftest.py")
    _repo(tmp_path, {name: "x" * (10 if "tiny" in name else 300) for name in names})
    picked = pick_canaries(names, ("python",), 5, tmp_path)
    assert sorted(picked) == ["src/a.py", "src/b.py"]
    assert pick_canaries(tuple(reversed(names)), ("python",), 5, tmp_path) == picked
    assert len(pick_canaries(names, ("python",), 1, tmp_path)) == 1


def test_recipes_with_default_parameters_and_makefile_lines_with_two_targets_are_seen(tmp_path: Path) -> None:
    just = detect(_repo(tmp_path / "a", {"justfile": "name := 'x'\n@check *args=\"\": lint\n    pytest\n"}), which=_everything)
    assert just.test is not None
    assert just.test.argv == ("just", "check")
    make = detect(_repo(tmp_path / "b", {"Makefile": "FOO ::= 1\ntest check: deps\n\ttrue\n"}), which=_everything)
    assert make.test is not None
    assert make.test.argv == ("make", "test")
    assert make.install == ()


def test_the_proposed_settings_name_the_install_command_the_factorys_install_step_reads(tmp_path: Path) -> None:
    locked = detect(_repo(tmp_path / "a", {"pyproject.toml": "", "uv.lock": ""}), which=_everything)
    assert '[run]\ninstall = ["uv", "sync"]' in settings(locked, Verdict("ready", ()), commit="abc")
    loose = detect(_repo(tmp_path / "b", {"requirements.txt": ""}), which=_everything)
    one = 'install = ["bash", "-c", "uv venv .venv && uv pip install --python .venv pytest -r requirements.txt"]'
    assert one in settings(loose, Verdict("ready", ()), commit="abc")  # two steps become the one command the setting holds
    assert "[run]" not in settings(detect(_repo(tmp_path / "c", {"pom.xml": ""}), which=_everything), Verdict("ready", ()), commit="abc")
