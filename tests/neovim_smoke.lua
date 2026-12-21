-- Run from the project root with Neovim and an ALE checkout on ALE_PATH.
local root = vim.fn.getcwd()
vim.opt.runtimepath:prepend(assert(vim.env.ALE_PATH, "set ALE_PATH to an ALE checkout"))
vim.opt.runtimepath:append(root)
vim.g.ale_linters = { python = { "agentlsp" } }
vim.g.ale_lint_on_enter = 0
vim.g.ale_lint_on_filetype_changed = 0
vim.g.ale_lint_on_text_changed = "never"
vim.cmd.runtime("plugin/ale.vim")
vim.cmd.runtime("plugin/agentlsp.lua")
assert(package.loaded.agentlsp == nil, "loading the plugin should defer setup")

vim.fn.mkdir(root .. "/tmp", "p")
local log_file = root .. "/tmp/agentlsp smoke.log"
vim.fn.writefile({}, log_file)
local logger = require("agentlsp.log")
assert(not pcall(logger.configure, { log_level = "verbose", log_file = log_file }))
logger.configure({ log_level = "warning", log_file = log_file })
logger.debug("hidden debug entry")
logger.warning("visible warning entry")
local filtered_log = table.concat(vim.fn.readfile(log_file), "\n")
assert(filtered_log:find("WARNING agentlsp.editor: visible warning entry", 1, true))
assert(not filtered_log:find("hidden debug entry", 1, true))
require("agentlsp").setup({
  executable = vim.env.AGENTLSP_BIN or root .. "/.venv/bin/agentlsp",
  agent = { root .. "/.venv/bin/python", root .. "/tests/echo_agent.py" },
  max_reply_chars = 256,
  context_lines = 0,
  context_chars = 0,
  log_level = "debug",
  log_file = log_file,
})

vim.cmd.edit(root .. "/tmp/agentlsp-smoke.py")
vim.bo.filetype = "python"
local buffer = vim.api.nvim_get_current_buf()

local function diagnostic_is(message)
  return vim.wait(5000, function()
    local items = vim.diagnostic.get(buffer)
    return #items == 1 and items[1].message == message
  end)
end

local function float_contains(message)
  return vim.wait(5000, function()
    for _, window in ipairs(vim.api.nvim_list_wins()) do
      if vim.api.nvim_win_get_config(window).relative ~= "" then
        local lines = vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(window), 0, -1, false)
        if table.concat(lines, "\n"):find(message, 1, true) then
          return true
        end
      end
    end
    return false
  end)
end

vim.keymap.set("x", "Q", "<Plug>(agentlsp-ask-selection)")
vim.keymap.set("n", "Q", "<Plug>(agentlsp-dismiss)")
vim.keymap.set("n", "gQ", "<Plug>(agentlsp-continue-discussion)")
vim.ui.input = function(_, callback)
  callback("What is selected?")
end
vim.api.nvim_buf_set_lines(buffer, 0, -1, false, { "a🦆é", "  run()" })
vim.cmd.normal({ args = { "gg0lvQ" } })
assert(
  diagnostic_is('Session 1, turn 1: What is selected? → "🦆"'),
  "the characterwise binding did not answer the selection"
)
local selection_diagnostic = vim.diagnostic.get(buffer)[1]
assert(
  selection_diagnostic.lnum == 0 and selection_diagnostic.col == 1,
  vim.inspect(selection_diagnostic)
)
vim.cmd.normal({ args = { "0lQ" } })
assert(
  vim.wait(5000, function()
    return #vim.diagnostic.get(buffer) == 0
  end),
  "the dismiss binding did not clear the selection answer"
)

vim.cmd.normal({ args = { "GVkQ" } })
assert(
  diagnostic_is('Session 2, turn 1: What is selected? → "a🦆é\\n  run()"'),
  "the linewise binding did not answer the selection"
)
vim.ui.input = function(_, callback)
  callback("Why?")
end
vim.cmd.normal({ args = { "gg0gQ" } })
assert(
  float_contains("Session 2, turn 2: Why?"),
  "the follow-up binding did not continue the selection's discussion"
)
vim.cmd.normal({ args = { "gg0Q" } })
assert(
  vim.wait(5000, function()
    return #vim.diagnostic.get(buffer) == 0
  end),
  "the dismiss binding did not clear the linewise answer"
)

vim.api.nvim_buf_set_lines(buffer, 0, -1, false, {
  "# agentlsp: explain this call",
  "run('🦆')",
})

local function select_action(number)
  vim.api.nvim_feedkeys(number .. "\r", "n", false)
  vim.cmd.ALECodeAction()
end

select_action("1")
assert(
  vim.wait(5000, function()
    return #vim.diagnostic.get(buffer) == 1
  end),
  "ALE did not receive the agent's answer"
)
local diagnostic = vim.diagnostic.get(buffer)[1]
assert(diagnostic.lnum == 1, vim.inspect(diagnostic))
assert(
  diagnostic.message == "Session 3, turn 1: explain this call → run('🦆')",
  vim.inspect(diagnostic)
)

vim.api.nvim_win_set_cursor(0, { 2, 0 })
select_action("2")
assert(float_contains("Session 3, turn 2: Why?"), "the follow-up did not appear in a float")

select_action("1")
assert(
  vim.wait(5000, function()
    return #vim.diagnostic.get(buffer) == 0
  end),
  "dismissing the annotation did not clear ALE's diagnostic"
)
vim.api.nvim_buf_set_lines(buffer, 0, -1, false, {
  "before",
  "# agentlsp: show context",
  "run()",
  "after",
})
vim.api.nvim_win_set_cursor(0, { 2, 0 })
select_action("1")
assert(
  vim.wait(5000, function()
    local items = vim.diagnostic.get(buffer)
    return #items == 1 and items[1].message:find("Session 4, turn 1: ", 1, true) == 1
  end),
  "the context query did not answer"
)
local context_reply = vim.diagnostic.get(buffer)[1].message
local context = vim.json.decode(context_reply:sub(#"Session 4, turn 1: " + 1))
assert(context.preceding_code == "" and context.following_code == "", vim.inspect(context))
assert(context.target_line == "run()", vim.inspect(context))
select_action("1")
assert(
  vim.wait(5000, function()
    return #vim.diagnostic.get(buffer) == 0
  end),
  "dismissing the context query did not clear its answer"
)

vim.api.nvim_buf_set_lines(buffer, 0, -1, false, {
  "# agentlsp: explain this call",
  string.rep("x", 300),
})
vim.api.nvim_win_set_cursor(0, { 1, 0 })
select_action("1")
local prefix = "Session 5, turn 1: explain this call → "
assert(
  diagnostic_is(prefix .. string.rep("x", 256 - vim.fn.strchars(prefix))),
  "the configured reply limit was not forwarded to the language server"
)
local log = table.concat(vim.fn.readfile(log_file), "\n")
for _, event in ipairs({
  "register linter",
  "executable check",
  "available=true",
  "LspAttach",
  "server starting",
  "LSP initialized",
  "code actions requested",
  "code actions returned",
  "ACP turn completed",
}) do
  assert(log:find(event, 1, true), "missing log event: " .. event)
end
assert(not log:find("explain this call", 1, true), "log contains question text")
assert(not log:find("run('🦆')", 1, true), "log contains source text")
assert(not log:find("Session 1, turn 1", 1, true), "log contains reply text")
print("agentlsp ALE smoke test passed")
