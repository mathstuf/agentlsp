local M = {}

local function warn(message)
  vim.notify("agentlsp: " .. message, vim.log.levels.WARN)
end

local function execute(client, buffer, command, arguments, on_reply)
  local sent = client:request("workspace/executeCommand", {
    command = command,
    arguments = arguments,
  }, function(err, reply)
    if err then
      if err.code ~= vim.lsp.protocol.ErrorCodes.RequestCancelled then
        warn(err.message)
      end
    elseif on_reply then
      on_reply(reply)
    end
  end, buffer)
  if not sent then
    warn("the language server disconnected")
  end
end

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
    execute(client, buffer, "agentlsp.followUp", { params.id, text }, function(reply)
      if type(reply) == "string" and vim.api.nvim_get_current_buf() == buffer then
        vim.lsp.util.open_floating_preview(vim.split(reply, "\n", { plain = true }), "plaintext", {
          border = "rounded",
          focus = false,
          max_width = 80,
          max_height = 18,
        })
      end
    end)
  end)
end

local function with_agent_client(buffer, callback)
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

local function selection_position(buffer, mark, encoding, inclusive_end)
  local row = mark[2] - 1
  local line = vim.api.nvim_buf_get_lines(buffer, row, row + 1, true)[1]
  -- getregionpos returns the one-based last byte for an inclusive end.
  local byte = math.max(0, math.min(mark[3] - (inclusive_end and 0 or 1), #line))
  return { line = row, character = vim.str_utfindex(line, encoding, byte) }, byte
end

function M.ask_selection()
  local mode = vim.fn.mode()
  if mode ~= "v" and mode ~= "V" then
    warn("use a characterwise or linewise Visual selection")
    return
  end

  local buffer = vim.api.nvim_get_current_buf()
  local uri = vim.uri_from_bufnr(buffer)
  local tick = vim.api.nvim_buf_get_changedtick(buffer)
  local region = vim.fn.getregionpos(vim.fn.getpos("v"), vim.fn.getpos("."), {
    type = mode,
    eol = true,
  })
  if #region == 0 then
    return
  end
  local first, last = region[1][1], region[#region][2]
  vim.cmd.normal({ args = { vim.keycode("<Esc>") }, bang = true })

  vim.ui.input({ prompt = "Ask Agent about the selection: " }, function(text)
    if not text or not text:find("%S") or not vim.api.nvim_buf_is_loaded(buffer) then
      return
    end
    vim.api.nvim_buf_call(buffer, function()
      with_agent_client(buffer, function(client)
        if not vim.api.nvim_buf_is_loaded(buffer)
          or vim.api.nvim_buf_get_changedtick(buffer) ~= tick
          or vim.uri_from_bufnr(buffer) ~= uri
        then
          warn("the buffer changed; select the code again")
          return
        end
        local commands = client.server_capabilities.executeCommandProvider
        if not commands or not vim.tbl_contains(commands.commands, "agentlsp.askSelection") then
          warn("update the installed agentlsp executable to ask about a selection")
          return
        end
        local start, first_byte = selection_position(buffer, first, client.offset_encoding, false)
        local finish, last_byte = selection_position(buffer, last, client.offset_encoding, true)
        local snapshot =
          vim.api.nvim_buf_get_text(buffer, start.line, first_byte, finish.line, last_byte, {})
        execute(client, buffer, "agentlsp.askSelection", {
          uri,
          { start = start, ["end"] = finish },
          text,
          table.concat(snapshot, "\n"),
        })
      end)
    end)
  end)
end

local function annotation_action(command)
  vim.lsp.buf.code_action({
    apply = true,
    context = { only = { "quickfix.agentlsp" } },
    filter = function(action)
      local value = action.command
      return (type(value) == "table" and value.command or value) == command
    end,
  })
end

function M.dismiss()
  annotation_action("agentlsp.dismiss")
end

function M.continue_discussion()
  annotation_action("agentlsp.discuss")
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
