# Unity projects

Design: https://claude.ai/artifact/B55ur9ASnZvPv5voZSnTfw. Nothing here has run against a real Unity Editor yet; see
[unity-confirm.md](unity-confirm.md) for the one script that checks the assumptions on the Mac.

A project says it is a Unity project in `yose.toml` on `origin/main`:

```toml
[unity]
project = "client"        # the Unity project folder inside the repository
target = "osxuniversal"   # -buildTarget; leave out for the project's own
editors = 2               # Editors at once on this machine, across every slot and repository
probe = "slot"            # the factory copies its probe file into the slot and keeps it out of commits; "off" for none
```

A workflow then checks with nodes whose command is `yose-unity` (the shell executor runs it itself; it is not a program on PATH):

```yaml
- id: unity-tests
  kind: gate
  exec: shell
  argv: [yose-unity, test, EditMode]   # or: [yose-unity, compile], [yose-unity, test, PlayMode], [yose-unity, preflight]
  timeout_s: 3600
```

Each node first brings the slot's `Library` to ready (seeded from the main checkout's when that one is warm), waits for one
of the machine's Editor seats, then runs. Its output starts with `pass`, `fail` (the change is wrong) or `error` (licence,
a second Editor, a timeout, no seat: nothing about the change). The same checks by hand: `python -m yosefactory.unity --help`.
