# sqlite-store: task

Repository: `shelf` (a monorepo of small Python packages). The package is in `packages/sqlite-store/` (source in `packages/sqlite-store/src`, tests in `packages/sqlite-store/tests`).

A reader that calls `sqlite_store.open_ro(path, schema)` while a writer is creating that database for the first time gets a `SchemaError` ("schema v0"): between the moment the writer creates the file and the moment its schema DDL commits, the file exists, has no tables and is at `user_version` 0. That state is "not there yet" and should be answered like a missing file: `open_ro` returns `None`, and a later `open_ro`, after the writer has finished, returns a connection. A version-0 file that already has tables is somebody else's database, not a creation in progress, and must still raise `SchemaError` mentioning `schema v0`. Opening for writing is unchanged.

## Interface

No new names. The writer's first-creation path must keep calling `sqlite_store.store.begin_immediate` through the module attribute, as it does now (callers replace that attribute).
