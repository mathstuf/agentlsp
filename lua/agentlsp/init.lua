local M = {}

local function open_discussion(err, params, ctx)
  if err or not params then
    return
  end
  local client = vim.lsp.get_client_by_id(ctx.client_id)
  local buffer = vim.api.nvim_get_current_buf()
  if not client or vim.uri_from_bufnr(buffer) ~= params.uri then
    return
  end

  vim.ui.input({ prompt = "Follow up with Agent: " }, function(text)
    if not text or not text:find("%S") or not client.attached_buffers[buffer] then
      return
    end
    client:request("workspace/executeCommand", {
      command = "agentlsp.followUp",
      arguments = { params.id, text },
    }, function(request_error, reply)
      if request_error then
        if request_error.code ~= vim.lsp.protocol.ErrorCodes.RequestCancelled then
          vim.notify("agentlsp: " .. request_error.message, vim.log.levels.WARN)
        end
        return
      end
      if type(reply) == "string" and vim.api.nvim_get_current_buf() == buffer then
        vim.lsp.util.open_floating_preview(vim.split(reply, "\n", { plain = true }), "plaintext", {
          border = "rounded",
          focus_id = "agentlsp.discussion",
          max_width = 80,
          max_height = 18,
        })
      end
    end, buffer)
  end)
end

function M.setup(opts)
  assert(vim.fn.has("nvim-0.11") == 1, "agentlsp requires Neovim 0.11 or later")
  assert(opts.agent and #opts.agent > 0, "agentlsp requires an ACP launch command")

  local args = {}
  if opts.agent_cwd then
    vim.list_extend(args, { "--agent-cwd", opts.agent_cwd })
  end
  if opts.timeout then
    vim.list_extend(args, { "--timeout", tostring(opts.timeout) })
  end
  table.insert(args, "--")
  vim.list_extend(args, opts.agent)

  local escaped = vim.tbl_map(function(arg)
    return vim.fn["ale#command#EscapeCommandPart"](vim.fn["ale#Escape"](arg))
  end, args)

  vim.lsp.handlers["agentlsp/openDiscussion"] = open_discussion
  for _, filetype in ipairs(opts.filetypes or { "python" }) do
    vim.fn["ale#linter#Define"](filetype, {
      name = "agentlsp",
      lsp = "stdio",
      executable = opts.executable or "agentlsp",
      command = "%e " .. table.concat(escaped, " "),
      project_root = function(buffer)
        local filename = vim.api.nvim_buf_get_name(buffer)
        if filename == "" then
          return ""
        end
        return vim.fs.root(buffer, ".git") or vim.fs.dirname(filename)
      end,
    })
  end
end

return M
