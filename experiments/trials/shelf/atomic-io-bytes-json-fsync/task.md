# atomic-io: task

Repository: `shelf` (a monorepo of small Python packages). The package is in `packages/atomic-io/` (source in `packages/atomic-io/src`, tests in `packages/atomic-io/tests`).

`atomic_io` has one entry point, `atomic_write_text(path, text)`: temp file in the same directory, fsync, replace. Callers that store bytes or JSON still hand-roll the same dance. Add an atomic write of exact bytes and an atomic write of a value as JSON, and give all three writers two keyword options. The JSON writer stores the JSON text plus one trailing newline, UTF-8 with non-ASCII characters written as they are (not `\u` escapes), with optional `indent` and `sort_keys`; a value JSON cannot encode raises `TypeError` and leaves the existing target and its directory untouched (no temp file left). `fsync` (default on) can be switched off: the swap is still atomic but `os.fsync` is not called. `keep_mode=True` gives the new file the permission bits of the file it replaces, or, with no file to replace, the process default (`0o666` minus the umask); by default the new file stays private to the owner (`0o600`), as today. `atomic_write_text`'s default behaviour is unchanged.

## Interface

In `atomic_io`: `atomic_write_bytes(path: Path, data: bytes, *, fsync: bool = True, keep_mode: bool = False) -> None`; `atomic_write_text(path: Path, text: str, *, fsync: bool = True, keep_mode: bool = False) -> None`; `atomic_write_json(path: Path, value: object, *, indent: int | None = None, sort_keys: bool = False, fsync: bool = True, keep_mode: bool = False) -> None`. With `fsync=True` one write calls `os.fsync` exactly once, looked up on the `os` module at call time.
