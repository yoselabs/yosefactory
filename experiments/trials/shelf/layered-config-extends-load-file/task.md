`layered_config.ConfigLayers` can only load one TOML text (`load(text, flags, home)`). Teams want a repo config file to inherit shared base files. Add file loading with inheritance to the `layered-config` package.

A TOML file may carry a top-level `extends` key: one path or a list of paths, each relative to the directory of the file that names it. `extends` is not a model field and never reaches the model. Bases are read first, in the order listed, and each base may extend further files; the extending file is applied last. When layers meet on the same dotted key: tables merge key by key, lists concatenate (base items first) and drop items already present, scalars from the later layer replace the earlier ones. The merged result then goes through exactly the same validation, flag layering and `source_of` behaviour as `load` does for a single text (a key that came from any file in the chain is `Source.FILE`).

The loaded result also says which file set each key: for a dotted key it gives the path of the file (the top file or one of its bases) whose value won, built by joining the extending file's directory with the `extends` entry as written (no resolving, no normalising); it gives `None` for a key set by a flag, left at its default, or loaded from text through `load`.

Refusals are values, as today (`Refused(reason, key, detail)`, with an empty `key` for these):
- a file that extends itself directly or through other files: the detail ends with `cycle: <a> -> <b> -> <a>` (the paths of the chain in order, joined by ` -> `);
- a chain longer than 8 files (the first file included): the detail contains `too deep` and the chain of paths joined by ` -> `;
- a base (or the top file) that cannot be read: the detail contains the chain `<top> -> ... -> <unreadable file>`;
- an `extends` value that is neither a string nor a list of strings.
These four use a new optional `extends` reason given when the `ConfigLayers` is built; when none was given they use its `default` reason. A TOML syntax error in any file of the chain keeps the `toml` reason and the detail names that file's path.

The existing `load` must behave exactly as before.

## Interface

- `ConfigLayers(model, toml=..., default=..., by_error=..., extends=None)`: new optional keyword field `extends`, a member of the same reason enum.
- `ConfigLayers.load_file(path: Path, flags: Mapping[str, object] | None = None, home: Path | None = None, read: Callable[[Path], str] = Path.read_text) -> Loaded[M] | Refused[R]`: `read` is the only file access.
- `Loaded.origin_of(key: str) -> Path | None`.
