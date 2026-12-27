Who may originate board commands can only be given on the command line (`--board-allowed-actor`, repeatable). Let a workspace carry the list in its own file, `.factory/config.json`, shaped `{"version": 1, "users": {"allowed": ["login", ...]}}`. Add the module `yosefactory.protocol.workspace_config` with `load(path: Path)` and `loads(text: str, *, source: str = ...)`; both return a `WorkspaceConfig` with `version` (int) and `allowed_actors` (a frozenset of logins). It must refuse by default: every problem raises `WorkspaceConfigError` and none yields an empty or open list. The error message must contain `cannot be read` for a file that cannot be read, `not valid JSON` for text that does not parse, `expected a JSON object` when the top level is not an object, `unsupported version` when `version` is missing or is not 1, `'users' must be an object` when `users` is missing or not an object, and `'users.allowed' must be` when `allowed` is missing, not a list, empty, or has a member that is not a non-empty string. In `yosefactory.runtime.loop.main`, when `--board-repo` is given without `--board-allowed-actor`, take the allowed actors from `<repo>/.factory/config.json` through this loader and stop with an argument-parser error when it cannot be loaded; a flag given explicitly still wins.

## Interface

New module `yosefactory.protocol.workspace_config` (file `src/yosefactory/protocol/workspace_config.py`):

- `class WorkspaceConfigError(Exception)` (any exception subclass)
- `class WorkspaceConfig` with attributes `version: int` and `allowed_actors: frozenset[str]`
- `def load(path: Path) -> WorkspaceConfig`
- `def loads(text: str, *, source: str = "<config>") -> WorkspaceConfig`
