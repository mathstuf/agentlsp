local ale = require("agentlsp.ale")
local log = require("agentlsp.log")

local M = {}

local function warn(message)
  vim.notify("agentlsp: " .. message, vim.log.levels.WARN)
end

local function execute(client, buffer, command, arguments, on_reply)
  log.debug("execute command=%s buffer=%d client=%d", command, buffer, client.id)
  local sent = client:request("workspace/executeCommand", {
    command = command,
    arguments = arguments,
  }, function(err, reply)
    if err then
      log.warning("command failed command=%s code=%s", command, tostring(err.code))
      if err.code ~= vim.lsp.protocol.ErrorCodes.RequestCancelled then
        warn(err.message)
      end
    elseif on_reply then
      on_reply(reply)
    end
    log.debug("command completed command=%s success=%s", command, tostring(err == nil))
  end, buffer)
  if not sent then
    log.warning("command not sent: server disconnected")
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
      ale.with_client(buffer, function(client)
        if
          not vim.api.nvim_buf_is_loaded(buffer)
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

local function annotation_action(command, range)
  vim.lsp.buf.code_action({
    apply = true,
    context = { only = { "quickfix.agentlsp" } },
    range = range,
    filter = function(action)
      local value = action.command
      return (type(value) == "table" and value.command or value) == command
    end,
  })
end

function M.ask()
  local buffer = vim.api.nvim_get_current_buf()
  local uri = vim.uri_from_bufnr(buffer)
  local tick = vim.api.nvim_buf_get_changedtick(buffer)
  local cursor = vim.api.nvim_win_get_cursor(0)
  ale.with_client(buffer, function()
    if
      not vim.api.nvim_buf_is_loaded(buffer)
      or vim.api.nvim_buf_get_changedtick(buffer) ~= tick
      or vim.uri_from_bufnr(buffer) ~= uri
    then
      warn("the buffer changed; invoke Ask Agent again")
      return
    end
    vim.api.nvim_buf_call(buffer, function()
      annotation_action("agentlsp.ask", { start = cursor, ["end"] = cursor })
    end)
  end)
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
  opts = vim.deepcopy(opts)
  opts.log_level, opts.log_file = log.configure(opts)
  log.info(
    "setup neovim=%s native_lsp=%s",
    tostring(vim.version()),
    tostring(vim.g.ale_use_neovim_lsp_api)
  )
  vim.api.nvim_create_autocmd({ "LspAttach", "LspDetach" }, {
    group = vim.api.nvim_create_augroup("agentlsp_logging", { clear = true }),
    callback = function(event)
      local client = vim.lsp.get_client_by_id(event.data.client_id)
      if client and client.server_info and client.server_info.name == "agentlsp" then
        log.info("%s buffer=%d client=%d", event.event, event.buf, client.id)
      end
    end,
  })
  ale.register(opts)
  vim.lsp.handlers["agentlsp/openDiscussion"] = open_discussion
end

return M
