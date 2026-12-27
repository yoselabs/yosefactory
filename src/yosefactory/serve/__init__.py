"""The local server behind the factory UI: one read model folded from the runner's own files, live updates, and intents back.

Nothing here is a second source of truth. Every figure in the read model is folded, on each refresh, from files the runner writes
(the journal, the per-run event files, the usage ledger, the slot leases); an owner's answer, stop, retry or approval is appended
to the intent log and shows as *pending* until the runner writes the event that confirms it. See ``README.md`` in this package.
"""

from yosefactory.serve.intents import Inbox, Intent, IntentError
from yosefactory.serve.model import ReadModel
from yosefactory.serve.web import Config, serve

__all__ = ["Config", "Inbox", "Intent", "IntentError", "ReadModel", "serve"]
