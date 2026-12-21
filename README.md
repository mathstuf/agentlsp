# agentlsp

Ask an ACP agent about code in your editor and get an answer attached to the
buffer as an LSP diagnostic.

## Install and configure Neovim

Install the executable from the checkout:

```sh
uv tool install .
```

Install this repository as a Neovim plugin with your plugin manager and load
[ALE](https://github.com/dense-analysis/ale) as a dependency. With Neovim's
built-in packages, put both repositories under `pack/<group>/opt/` in your
site directory (with directory names `ale` and `agentlsp`), then use
`:packadd ale` and `:packadd agentlsp`.

Configure the ACP launch command after loading ALE. This minimal example enables
only `agentlsp` for Python; add it alongside any linters you already use.

```lua
vim.g.ale_linters = { python = { "agentlsp" } }
require("agentlsp").setup({
  filetypes = { "python" },
  agent = { "/path/to/your-sandboxed-acp-launcher" },
  -- agent_env = { "XDG_RUNTIME_DIR" }, -- extra inherited variable names
  -- agent_cwd = "/workspace", -- absolute path as the agent sees it
  -- timeout = 45,            -- seconds per ACP turn
  -- max_reply_chars = 4000,  -- retained characters per reply
  -- context_lines = 4,       -- surrounding lines per side
  -- context_chars = 1200,    -- surrounding characters per side
  -- log_level = "debug",    -- troubleshoot editor/server communication
  -- log_file = "/absolute/path/to/agentlsp.log",
})
```

Use Neovim 0.11 or newer with ALE's native LSP integration
(`g:ale_use_neovim_lsp_api`, enabled by default).
The `agentlsp` executable must be on Neovim's `PATH`; alternatively pass
`executable = "/path/to/agentlsp"` to `setup`.

See `:help agentlsp` for setup and mappings. For a manual installation, generate
the help tags once with `:helptags /path/to/agentlsp/doc`.

In a named buffer, put a question on its own comment line immediately above the
line it refers to:

```python
# agentlsp: explain this call
results = search(query)
```

On either line, invoke `:ALECodeAction` and choose **Ask Agent**. The answer
appears on the code line as an informational diagnostic. Read it with
`vim.diagnostic.open_float()` or `:ALEDetail`. At the same location,
`:ALECodeAction` offers **Agent: Dismiss** and **Agent: Continue discussion**.
Continue prompts for text and shows the reply in a floating window, using the
ACP session that answered the original question.

The prototype accepts `#`, `//`, `--`, and `;` comment prefixes. It sends a small
window of unsaved buffer text only when you invoke an action. Editing the
question, its nearby context, or its location invalidates the annotation.
Opening and typing in buffers never initiates a model request.

To ask the comment question at the cursor without opening the code-action
picker, bind the normal-mode action:

```lua
vim.keymap.set("n", "<leader>aq", "<Plug>(agentlsp-ask)")
```

The cursor may be on the comment or its target line. The action starts the ALE
language server if needed and executes only **Ask Agent**, not Dismiss or
Continue discussion. You can also bind `require("agentlsp").ask` directly:

```lua
vim.keymap.set("n", "<leader>aq", require("agentlsp").ask)
```

### Ask about a selection

Bind the selection action in Visual mode. Select characters or whole lines,
then press the binding and enter your question. No source comment is needed. The
agent receives only the selected text (up to 4,000 characters), and the
answer is attached to that range. The optional normal-mode bindings act on
annotations at the cursor.

```lua
vim.keymap.set("x", "<leader>aq", "<Plug>(agentlsp-ask-selection)")
vim.keymap.set("n", "<leader>ad", "<Plug>(agentlsp-dismiss)")
vim.keymap.set("n", "<leader>ac", "<Plug>(agentlsp-continue-discussion)")
```

You can also bind the Lua functions `ask`, `ask_selection`, `dismiss`, and
`continue_discussion` from `require("agentlsp")` directly.

## Agent launch

`agentlsp` is a stdio LSP server. The `agent` array above is the command and
arguments for the ACP v1 subprocess, corresponding to:

```sh
agentlsp --agent-cwd /workspace -- /path/to/your-sandboxed-acp-launcher
```

### Launcher environment

The ACP SDK inherits only a small default set of environment variables, such as
`HOME` and `PATH`; it does not inherit the entire Neovim/server environment.
If your launcher needs additional variables, opt in by name:

```lua
require("agentlsp").setup({
  agent = { "jai", "opencode", "acp" },
  agent_env = { "XDG_RUNTIME_DIR" },
})
```

The equivalent CLI option is repeatable and goes before `--`:

```sh
agentlsp --agent-env XDG_RUNTIME_DIR -- jai opencode acp
```

`agent_env` defaults to an empty list. Selected values are read from the server's
environment when the subprocess launches, added to the SDK's existing defaults,
and passed unchanged to the launcher. Unset variables are ignored; set-but-empty
values are preserved. Supply names only, not `NAME=value` assignments.

Only opt in to variables the launcher needs: these values may also reach the
agent unless the launcher removes them. agentlsp does not log their values,
though an agent could print them to the captured stderr stream. Both the server
executable and Neovim plugin must be updated to use this option.

### Reply and context limits

The following startup options are available through Neovim's `setup` or the
server command line. Restart the language server after changing them.

| Neovim option | CLI option | Default |
| --- | --- | --- |
| `max_reply_chars` | `--max-reply-chars` | 4,000 |
| `context_lines` | `--context-lines` | 4 |
| `context_chars` | `--context-chars` | 1,200 |

`max_reply_chars` must be a positive integer. It caps the text retained from
each streamed answer, including follow-ups; it does not cap the agent's token
generation.

For comment questions, each side of the target uses at most `context_lines`
lines and `context_chars` characters, keeping the text nearest the target.
Both values must be nonnegative integers; zero for either disables surrounding
context. Characters are Unicode code points, and line endings count toward
the context character budget. Only edits within the retained context invalidate
an annotation, apart from changes to the question, target, or their location.

These settings do not change the 1,600-character target-line prompt cap or the
4,000-character visual-selection cap.

### Troubleshooting

If **Ask Agent** is missing:

1. Check `:set filetype?` and `:ALEInfo`. `agentlsp` must be **enabled**, not
   merely listed as available. Bash buffers normally use filetype `sh`, not
   `bash`; include that filetype in `setup`.
2. `setup` registers linters but does not enable them. ALE selects
   `g:ale_linters` entries by filetype. When updating this Vim variable from
   Lua, modify a local copy and assign it back:

   ```lua
   local linters = vim.g.ale_linters or {}
   linters.python = linters.python or {}
   table.insert(linters.python, "agentlsp")
   vim.g.ale_linters = linters
   ```
3. Check `:lua print(vim.fn.executable("agentlsp"))`; it should print `1`,
   or configure `executable` with the full installed path.
4. Put the cursor on the question comment or the code line immediately below
   it. Use a supported comment prefix (`#`, `//`, `--`, or `;`), a nonempty
   question of at most 1,000 characters, and a nonblank target line.

To trace the failure, add `log_level = "debug"` to your existing `setup` call
and restart Neovim. Editor and server logs append to
`vim.fn.stdpath("log") .. "/agentlsp.log"` by default; `log_file` overrides
that location. Reinstall the server after updating the plugin
(`uv tool install --force .`) so both understand the logging options.

Look for `register linter` and `executable check` (editor), `server starting`
and `LSP initialized` (server), then `code actions requested`. Missing stages
show where communication stopped. `question rejected` and `code actions
returned` explain why a request did not offer **Ask Agent**. ACP startup is
lazy: no ACP log entries are expected until you invoke an action.

Log levels are `debug`, `info`, `warning` (default), and `error`. For a standalone
server, pass `--log-level debug --log-file /path/to/agentlsp.log` before `--`;
without `--log-file`, logs go to stderr, never LSP stdout. The CLI requires the
log directory to exist; the plugin creates it.

agentlsp's own diagnostic records include paths, document URIs, positions,
counts, timings, and exception types/stack locations, but not source, questions,
replies, environment variables, or launch arguments. Protocol-library debug
logging is not enabled.

ACP subprocess stderr is also copied into the log file as warning-level
`ACP stderr:` entries, including output during initialization and shutdown.
It is still forwarded to the server's stderr, without duplication when no log
file is configured. Long or partial lines may span multiple log entries;
invalid UTF-8 is replaced in the log while the original bytes are forwarded.
**Agent stderr is not redacted and may contain source, replies, or secrets.**
Treat this file and Neovim's separate LSP log as potentially sensitive. Log files
append across restarts; remove or rotate them when finished troubleshooting.

### Sandboxing

Use an OS sandbox or container launcher for a real agent. `agentlsp` declines
ACP tool permission requests and does not offer client filesystem or terminal
capabilities, but the launcher controls what the agent process itself can
access. The agent only needs the supplied snippet for these questions; a
launcher can use an empty working directory and grant only the credentials and
network access the provider needs. If the launcher changes the working
directory layout, set `agent_cwd` to the directory inside the sandbox. Otherwise
it defaults to the LSP workspace root.

For example, if your agent is installed in a Podman image, use a launch argv
like the following, substituting your image and its ACP command:

```lua
agent_cwd = "/",
agent = {
  "podman", "run", "--rm", "-i", "--read-only",
  "--tmpfs", "/tmp", "--env", "HOME=/tmp",
  "your-acp-image", "your-agent", "--acp",
},
```

This passes stdin/stdout through without mounting the project or your home.
Configure provider authentication for that specific image if it needs it.

## Project instructions

`agentlsp` does not read or send `AGENTS.md` or other project instructions.
The configured ACP agent may load project metadata from its session working
directory according to its own rules, but only if the launcher gives it access.
An empty sandbox without the project mounted will not expose those files.

## Develop

```sh
uv sync --locked
uv run --no-sync pytest
uv run --no-sync ruff check src tests
uv run --no-sync ruff format --check src tests
git ls-files -z | xargs -0 uv run --no-sync codespell --
uv run --no-sync zizmor --offline --persona auditor --strict-collection .github
stylua --check lua plugin tests/neovim_smoke.lua
uv build --no-sources
```

Install StyLua 2.7.0 separately for the Lua formatting check; its configuration
is in `.stylua.toml`. To apply formatting, run either formatter without `--check`.

GitHub Actions runs these checks on pull requests and pushes to `master`.
It tests Python 3.11 and exercises ALE with Neovim 0.11.6, 0.12.7, and 0.13.0.
Actions and the ALE checkout use immutable commit references. Dependabot checks
action updates weekly with a seven-day cooldown; update tool and editor versions in
`.github/workflows/ci.yml` when changing the supported versions.

For a no-model editor smoke test, point `agent` at the deterministic test agent
using the project's Python environment:

```lua
agent = {
  "/path/to/agentlsp/.venv/bin/python",
  "/path/to/agentlsp/tests/echo_agent.py",
}
```

To exercise `:ALECodeAction`, diagnostics, and the follow-up float headlessly:

```sh
ALE_PATH=/path/to/ale nvim --headless -u NONE -i NONE -n -l tests/neovim_smoke.lua
```
