local M = {}
local log = require("agentlsp.log")

local function warn(message)
  log.warning("%s", message)
  vim.notify("agentlsp: " .. message, vim.log.levels.WARN)
end

local function project_root(buffer)
  local filename = vim.api.nvim_buf_get_name(buffer)
  if filename == "" then
    log.debug("project root unavailable: unnamed buffer=%d", buffer)
    return ""
  end
  local root = vim.fs.root(buffer, ".git") or vim.fs.dirname(filename)
  log.debug("project root buffer=%d root=%q", buffer, root)
  return root
end

function M.register(opts)
  local args = {}
  if opts.agent_env ~= nil then
    assert(
      type(opts.agent_env) == "table" and vim.islist(opts.agent_env),
      "agentlsp: agent_env must be a list of variable names"
    )
    for _, name in ipairs(opts.agent_env) do
      assert(
        type(name) == "string" and name ~= "" and not name:find("[=%z]"),
        "agentlsp: agent_env requires nonempty variable names without '=' or NUL"
      )
      table.insert(args, "--agent-env=" .. name)
    end
  end
  for _, name in ipairs({ "log_level", "log_file" }) do
    vim.list_extend(args, { "--" .. name:gsub("_", "-"), opts[name] })
  end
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
    log.info("register linter filetype=%q", filetype)
    vim.fn["ale#linter#Define"](filetype, {
      name = "agentlsp",
      lsp = "stdio",
      executable = function(buffer)
        local executable = opts.executable or "agentlsp"
        log.debug(
          "executable check buffer=%d executable=%q available=%s",
          buffer,
          executable,
          tostring(vim.fn.executable(executable) == 1)
        )
        return executable
      end,
      command = "%e " .. table.concat(escaped, " "),
      project_root = project_root,
    })
  end
end

function M.with_client(buffer, callback)
  log.debug("find ALE client buffer=%d", buffer)
  for _, linter in ipairs(vim.fn["ale#lsp_linter#GetEnabled"](buffer)) do
    if linter.name == "agentlsp" then
      -- ALE only accepts diagnostics after its lint path has registered the linter.
      vim.fn["ale#engine#InitBufferInfo"](buffer)
      vim.fn["ale#lsp_linter#CheckWithLSP"](buffer, linter)
      local started = vim.fn["ale#lsp_linter#StartLSP"](buffer, linter, function(_, details)
        local client = vim.lsp.get_clients({ bufnr = buffer, name = details.connection_id })[1]
        if client then
          log.info("client attached buffer=%d client=%d", buffer, client.id)
          callback(client)
        else
          warn("the ALE language server did not attach to this buffer")
        end
      end)
      log.debug("ALE StartLSP result=%s buffer=%d", tostring(started), buffer)
      if started == 0 then
        warn("ALE could not start the language server; see :ALEInfo")
      end
      return
    end
  end
  warn("enable the agentlsp linter for this buffer")
end

return M
