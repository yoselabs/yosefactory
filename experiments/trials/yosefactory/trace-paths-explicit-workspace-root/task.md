Trace lines print file paths relative to the run's workspace, but the tracer takes the root from whichever repository the rendering process itself lives in. So when a saved stream is replayed somewhere else (for example `board.trace_comment.render` composing an issue comment after the run), paths are not shortened and the output depends on where the replay happens. Let the caller name the traced run's workspace: `StreamReader(path, ..., workspace_root="/abs/dir")` and `trace_comment.render(..., workspace_root="/abs/dir")`. When none is given, only the fixed container mount `/data/workspace` counts as the root. The same stream must render the same lines from any working directory, and the live executor run should pass its own workspace through.

## Interface

- `yosefactory.executor.stream.StreamReader(path, sink=..., workspace_root: str | None = None)`: new keyword argument.
- `yosefactory.board.trace_comment.render(stream, <existing second argument>, workspace_root: str | None = None)`: new keyword argument.
