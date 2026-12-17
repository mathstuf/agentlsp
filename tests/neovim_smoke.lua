-- Run from the project root with Neovim and an ALE checkout on ALE_PATH.
local root = vim.fn.getcwd()
vim.opt.runtimepath:prepend(assert(vim.env.ALE_PATH, "set ALE_PATH to an ALE checkout"))
vim.opt.runtimepath:append(root)
vim.g.ale_linters = { python = { "agentlsp" } }
vim.cmd.runtime("plugin/ale.vim")

require("agentlsp").setup({
  executable = vim.env.AGENTLSP_BIN or root .. "/.venv/bin/agentlsp",
  agent = { root .. "/.venv/bin/python", root .. "/tests/echo_agent.py" },
})

vim.fn.mkdir(root .. "/tmp", "p")
vim.cmd.edit(root .. "/tmp/agentlsp-smoke.py")
vim.bo.filetype = "python"
local buffer = vim.api.nvim_get_current_buf()
vim.api.nvim_buf_set_lines(buffer, 0, -1, false, {
  "# agentlsp: explain this call",
  "run('🦆')",
})

local function select_action(number)
  vim.api.nvim_feedkeys(number .. "\r", "n", false)
  vim.cmd.ALECodeAction()
end

select_action("1")
assert(vim.wait(5000, function()
  return #vim.diagnostic.get(buffer) == 1
end), "ALE did not receive the agent's answer")
local diagnostic = vim.diagnostic.get(buffer)[1]
assert(diagnostic.lnum == 1, vim.inspect(diagnostic))
assert(
  diagnostic.message == "Session 1, turn 1: explain this call → run('🦆')",
  vim.inspect(diagnostic)
)

vim.ui.input = function(_, callback)
  callback("Why?")
end
vim.api.nvim_win_set_cursor(0, { 2, 0 })
select_action("2")
assert(vim.wait(5000, function()
  for _, window in ipairs(vim.api.nvim_list_wins()) do
    if vim.api.nvim_win_get_config(window).relative ~= "" then
      local lines = vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(window), 0, -1, false)
      if table.concat(lines, "\n"):find("Session 1, turn 2: Why?", 1, true) then
        return true
      end
    end
  end
  return false
end), "the follow-up did not appear in a float")

select_action("1")
assert(
  vim.wait(5000, function()
    return #vim.diagnostic.get(buffer) == 0
  end),
  "dismissing the annotation did not clear ALE's diagnostic"
)
print("agentlsp ALE smoke test passed")
