from __future__ import annotations

from typing import TYPE_CHECKING

from static_page_check import html_problems, motion_problems, served_problems, unsafe_sink_problems

if TYPE_CHECKING:
    from pathlib import Path

_MOTION = "@media (prefers-reduced-motion: reduce) { *, ::before, ::after { animation: none !important; transition: none !important } }"


def tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_a_page_that_builds_dom_from_data_has_no_unsafe_sink(tmp_path: Path) -> None:
    root = tree(tmp_path, {"a.js": "node.textContent = title;", "vendor/rt.js": "x.innerHTML = 1"})
    assert unsafe_sink_problems(root, vendored=["vendor/rt.js"]) == []


def test_each_unsafe_sink_is_named_with_its_file(tmp_path: Path) -> None:
    root = tree(tmp_path, {"a.js": "n.innerHTML = t; eval(t); new Function(t)", "ok.js": ""})
    assert unsafe_sink_problems(root) == [f"a.js: unsafe sink '{s}'" for s in ("innerHTML", "eval(", "new Function")]
    assert unsafe_sink_problems(root, sinks=["textContent"]) == []


def test_served_must_equal_shipped(tmp_path: Path) -> None:
    root = tree(tmp_path, {"index.html": "", "app.js": "", "css/a.css": "", "a.input.css": "", "notes.txt": ""})
    assert served_problems(root, {"index.html", "app.js", "css/a.css"}, ignore=["a.input.css"]) == []
    assert served_problems(root, {"index.html", "gone.js"}, ignore=["a.input.css"]) == [
        "app.js: shipped but not served",
        "css/a.css: shipped but not served",
        "gone.js: served but not shipped",
    ]


def test_ids_must_be_unique_and_aria_references_must_resolve(tmp_path: Path) -> None:
    root = tree(
        tmp_path,
        {"a.html": '<div id="x"></div><p id="x"></p><button aria-controls="nope other"></button><div id="other" aria-labelledby="x">'},
    )
    assert html_problems(root) == ["a.html: duplicate id 'x'", "a.html: aria-controls 'nope' matches no id"]


def test_a_dialog_needs_a_name_and_a_tab_and_panel_name_each_other(tmp_path: Path) -> None:
    good = '<div role="tablist"><a id="t" role="tab" aria-controls="p"></a></div><div id="p" role="tabpanel" aria-labelledby="t"></div>'
    root = tree(tmp_path, {"good.html": good + '<div id="d" role="dialog" aria-label="Detail"></div>'})
    assert html_problems(root) == []
    bad = '<a id="t" role="tab" aria-controls="p"></a><div id="p"></div><div role="dialog" id="d"></div>'
    root = tree(tmp_path / "bad", {"bad.html": bad})
    assert sorted(html_problems(root)) == [
        "bad.html: dialog 'd' has no accessible name",
        "bad.html: tab 't' and its panel 'p' do not name each other",
    ]


def test_one_reduced_motion_block_outside_layers_is_required(tmp_path: Path) -> None:
    root = tree(
        tmp_path,
        {
            "ok.css": f".a {{ animation: x 1s }}\n{_MOTION}",
            "none.css": ".a {}",
            "twice.css": _MOTION + _MOTION,
            "layered.css": f"@layer base {{ {_MOTION} }}",
            "weak.css": "@media (prefers-reduced-motion: reduce) { * { animation: none } }",
        },
    )
    got = motion_problems(root, ["ok.css", "none.css", "twice.css", "layered.css", "weak.css", "gone.css"])
    assert [p.split(":")[0] for p in got] == ["none.css", "twice.css", "layered.css", "weak.css", "gone.css"]


def test_a_missing_directory_is_a_problem(tmp_path: Path) -> None:
    gone = tmp_path / "gone"
    assert unsafe_sink_problems(gone) == served_problems(gone, []) == html_problems(gone) == motion_problems(gone, []) == [
        f"{gone}: not a directory"
    ]
