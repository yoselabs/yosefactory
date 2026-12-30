# Unity run contracts

Editor runs are judged from their evidence, never only their exit code. `pass`
means the run established success; `fail` means compiler errors or failing tests
should return to the author; `error` means the run itself did not hold and says
nothing about the change. CLI exit codes are respectively 0, 1 and 3. Checks
refuse unprepared slots. Log patterns target Unity 6.x; `confirm.py` checks these
assumptions against a real Editor on a Mac.

## Evidence and launch

`Project` holds a project folder and its requested Editor version, read from
`ProjectSettings/ProjectVersion.txt`. `YOSE_UNITY` overrides the binary path;
otherwise it is sought in the macOS Hub install folder. `UnityError` means
nothing was started because the project, Editor or slot could not run.

`Editor.out` receives logs, results and proofs; `Editor.target` supplies
`-buildTarget`. Launching runs outside the project directory and kills the whole
process group at timeout. Licence and lock failures take priority because they
explain later log lines. Compiler errors take priority over exit status because
Unity has exited zero with compiler errors. A common judgment of `None` means
the verb's own evidence must decide. `Outcome.kind` names a non-pass reason;
`Outcome.proof` identifies the evidence supporting a pass.

Compilation with the probe requires this launch's nonce after import and compile
finish cleanly; without the probe exit status is the available proof. Tests read
NUnit 3 counts and failed cases. Missing, oversized or non-test-run XML cannot
prove success. `-quit` is not supported with `-runTests`. Even if all tests pass,
a nonzero Editor exit means something outside the tests failed. Screenshots use
the scene camera and need graphics, so they omit `-nographics`. Agent output
shows the verdict and a bounded failure list; the full log remains on disk.

## Repository checks

Text merges require Force Text serialization and Visible Meta Files. Assets
need matching `.meta` files with unique GUIDs. Hidden files, `~` and `.tmp`
entries, and `cvs` match Unity's own skipped names. LFS pointers must be resolved
before import because Unity would otherwise import pointer text as the asset.
Size checks examine added or changed non-LFS files since the chosen base.

Scenes, prefabs and other YAML assets use the Smart Merge attributes. The driver
is installed separately per clone because its path depends on the Editor
version. `UnityYAMLMerge` is sought in `Contents/Helpers` (Unity 6.7 layout) or
`Contents/Tools`. Headless merging has no fallback tool and writes no conflict
markers, so its nonzero exit is the only conflict signal. Its arguments are
base, theirs, ours and output. Without the attributes Git never asks the driver.

## Slot state

State is derived from disk. The state folder defaults to `<project>/Logs/yose`,
which Unity ignore rules cover and a Library copy does not carry. `open.json` is
written before each launch and removed only after an outcome whose evidence can
be trusted. A remaining marker means import may have been interrupted.
`ready.json` records the inputs last warmed: Editor version, package inputs and
build target. States are cold, busy, suspect, stale and ready. Running Editor
PIDs are found from command lines.

A live Editor prevents a second launch, which would fail and prove nothing.
A dead Editor's stale lock is cleared before a guarded launch. Settled outcomes
mean the Editor ended by itself and its output can be trusted; all other
outcomes leave the slot suspect. Seeding copies a warm Library, using copy on
write where possible, into an ignored staging name before renaming it. It
refuses missing, open or interrupted sources and projects with a Library.
A ready slot is left alone; repeated suspect states rename the Library aside
rather than deleting it. Only passing warm runs stamp readiness; a base that
does not compile stamps nothing. `Prepared` records the original state, whether
seeding or setting aside occurred, and any warm outcome.

Confirmation copies never carry a live Editor's lock. Its LFS inspection uses
plain Git because `git lfs env` creates folders and the project must remain
untouched. These dataclasses are internal records; their CLI output uses ordinary
serialized dictionaries, not schemas derived from their docstrings.
