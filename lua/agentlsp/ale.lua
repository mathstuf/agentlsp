local M = {}

local function warn(message)
  vim.notify("agentlsp: " .. message, vim.log.levels.WARN)
end

local function project_root(buffer)
  local filename = vim.api.nvim_buf_get_name(buffer)
  if filename == "" then
    return ""
  end
  return vim.fs.root(buffer, ".git") or vim.fs.dirname(filename)
end

function M.register(opts)
  local args = {}
  if opts.agent_cwd then
    vim.list_extend(args, { "--agent-cwd", opts.agent_cwd })
  end
  if opts.timeout then
    vim.list_extend(args, { "--timeout", tostring(opts.timeout) })
  end
  for _, name in ipairs({ "max_reply_chars", "context_lines", "context_chars" }) do
    if opts[name] ~= nil then
      vim.list_extend(args, { "--" .. name:gsub("_", "-"), tostring(opts[name]) })
    end
  end
  table.insert(args, "--")
  vim.list_extend(args, opts.agent)

  local escaped = vim.tbl_map(function(arg)
    return vim.fn["ale#command#EscapeCommandPart"](vim.fn["ale#Escape"](arg))
  end, args)

  for _, filetype in ipairs(opts.filetypes or { "python" }) do
    vim.fn["ale#linter#Define"](filetype, {
      name = "agentlsp",
      lsp = "stdio",
      executable = opts.executable or "agentlsp",
      command = "%e " .. table.concat(escaped, " "),
      project_root = project_root,
    })
  end
end

function M.with_client(buffer, callback)
  for _, linter in ipairs(vim.fn["ale#lsp_linter#GetEnabled"](buffer)) do
    if linter.name == "agentlsp" then
      -- ALE only accepts diagnostics after its lint path has registered the linter.
      vim.fn["ale#engine#InitBufferInfo"](buffer)
      vim.fn["ale#lsp_linter#CheckWithLSP"](buffer, linter)
      local started = vim.fn["ale#lsp_linter#StartLSP"](buffer, linter, function(_, details)
        local client = vim.lsp.get_clients({ bufnr = buffer, name = details.connection_id })[1]
        if client then
          callback(client)
        else
          warn("the ALE language server did not attach to this buffer")
        end
      end)
      if started == 0 then
        warn("ALE could not start the language server; see :ALEInfo")
      end
      return
    end
  end
  warn("enable the agentlsp linter for this buffer")
end

return M
