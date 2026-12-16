# rendered by `blueprint gate render` sha256=a52b5d22b20eeeb8: never edit
# Rendered by `blueprint gate render` -- never edit; a recipe of the same name in the repo's justfile replaces it
# only through a declared override (gate.recipe-shadowing).
# Python files and functions stay under the caps of [tool.shelf-size] (source lines: no blanks, comments or docstrings).
# `size` reads the files changed against the upstream (every tracked one when that cannot be told); an old oversized file is no baseline.
[group('gate')]
size:
    uv run python -I -m blueprint.size --repo {{ justfile_directory() }}
