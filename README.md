# agentlsp

Ask an ACP agent about code in your editor and get an answer attached to the
buffer as an LSP diagnostic.

## Install

```sh
uv tool install .
```

## Project instructions

`agentlsp` does not read or send `AGENTS.md` or other project instructions.
The configured ACP agent may load project metadata from its session working
directory according to its own rules, but only if the launcher gives it access.
An empty sandbox without the project mounted will not expose those files.

## Develop

```sh
uv sync
uv run pytest --basetemp=tmp/pytest
uvx ruff format --check .
```
