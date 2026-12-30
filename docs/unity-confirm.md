# Confirming the Unity slot assumptions on the Mac

`src/yosefactory/unity/confirm.py` answers ten questions the Unity slot design could only read from documentation: where the
Editor and UnityYAMLMerge are, whether an APFS clone of a project (with its `Library`) opens without a reimport, whether
the licence runs two Editors at once, what a second Editor on one project, a compile error and a killed run look like
(exit codes and log lines), whether the probe and a batch-mode screenshot work, how EditMode tests report, and where LFS
objects live.

Run it once, from the yosefactory checkout: `python3 src/yosefactory/unity/confirm.py /path/to/the/unity/project`

- It only reads the project. Every Editor run happens in two throwaway copies under `~/.cache/yose-unity-confirm/<time>`.
- Disk: the copies are APFS clones, so close to nothing at first; they grow by whatever the Editor rewrites.
- Time: about ten Editor starts. Minutes if the cloned `Library` is accepted; a full import per copy if it is not (that is Q3's answer).
- An open Editor on the real project is fine. Each run is killed after 30 minutes (`YOSE_CONFIRM_TIMEOUT`).
- `YOSE_CONFIRM_ONLY="3 6"` reruns single questions.

Paste `answers.txt` (its path is the last line printed) back into the thread. Logs stay in the same folder until you delete it.
