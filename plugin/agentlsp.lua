if vim.g.loaded_agentlsp or vim.fn.has("nvim-0.11") == 0 then
  return
end
vim.g.loaded_agentlsp = true

vim.keymap.set("n", "<Plug>(agentlsp-ask)", function()
  require("agentlsp").ask()
end, { desc = "Ask Agent about comment question" })

vim.keymap.set("x", "<Plug>(agentlsp-ask-selection)", function()
  require("agentlsp").ask_selection()
end, { desc = "Ask Agent about selection" })

vim.keymap.set("n", "<Plug>(agentlsp-dismiss)", function()
  require("agentlsp").dismiss()
end, { desc = "Dismiss agent annotation" })

vim.keymap.set("n", "<Plug>(agentlsp-continue-discussion)", function()
  require("agentlsp").continue_discussion()
end, { desc = "Continue agent discussion" })
