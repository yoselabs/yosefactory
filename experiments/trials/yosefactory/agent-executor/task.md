Workflow nodes of kind agent (`exec: prompt`) cannot run: the `yose run` verb only knows the `shell` executor. Add an executor for them that performs one headless Claude Code run in the slot through shelf's `any-agent` package (already installed; read it in `.venv/lib/python3.12/site-packages/any_agent`), and register it in `yose run` under the name `prompt`. The prompt given to the agent is built from, in this order: the text of the node's `prompt` file (a path relative to the slot, whitespace-stripped), a section `## Task` followed on the next line by the task text, one section `## Output of <node id>` per earlier node that produced non-blank output (name line, then the text, at most its last 4000 characters), and, when the previous attempt failed, a final section that names the previous attempt as `attempt <n-1>` and carries the failure feedback. The run uses the `claude` executable found on the current `PATH`, the slot as working folder, the node's model and timeout, write access, and a small environment (PATH, HOME and the like). The node is ok exactly when any-agent reports the run's outcome state as `done`; then its output is the agent's answer text (last 4000 characters). A run that dies or fails is not ok and its output is a non-empty text saying what state it ended in and why.

## Interface

New module `yosefactory.agent` (file `src/yosefactory/agent.py`):

- `def compose(node: any_workflow.Node, ctx: yosefactory.runner.Context) -> str`
- `def agent(node: any_workflow.Node, ctx: yosefactory.runner.Context) -> yosefactory.runner.Outcome`
- `Context` and `Outcome` are the existing ones in `yosefactory.runner` (`Context(task, slot, outputs, feedback, attempt, run)`).

## Environment

The virtual environment in `.venv` is already complete: it has every package this ticket needs, including shelf's `any-agent`. Run tests with `.venv/bin/python -m pytest`. Do not run `uv sync` or `uv run` and do not recreate `.venv`: that would remove packages. Editing `pyproject.toml` or `uv.lock` is not required.
