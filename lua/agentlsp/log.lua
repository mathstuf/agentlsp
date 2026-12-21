local M = {}
local levels = { debug = 10, info = 20, warning = 30, error = 40 }
local threshold = levels.warning
local filename
local failed = false

function M.configure(opts)
  local level = opts.log_level or "warning"
  assert(levels[level], "agentlsp: log_level must be debug, info, warning, or error")
  local path = opts.log_file or (vim.fn.stdpath("log") .. "/agentlsp.log")
  assert(type(path) == "string" and path ~= "", "agentlsp: log_file must be a nonempty path")
  filename = vim.fn.fnamemodify(path, ":p")
  vim.fn.mkdir(vim.fn.fnamemodify(filename, ":h"), "p")
  threshold = levels[level]
  failed = false
  return level, filename
end

local function write(level, format, ...)
  if not filename or levels[level] < threshold then
    return
  end
  local file = io.open(filename, "a")
  if file then
    local message = string.format(format, ...):gsub("[\r\n]", " ")
    local ok = file:write(
      os.date("%Y-%m-%d %H:%M:%S"),
      " ",
      level:upper(),
      " agentlsp.editor: ",
      message,
      "\n"
    )
    local closed = file:close()
    if ok and closed then
      return
    end
  end
  if not failed then
    failed = true
    vim.notify("agentlsp: cannot write log file " .. filename, vim.log.levels.WARN)
  end
end

for name in pairs(levels) do
  M[name] = function(...)
    write(name, ...)
  end
end

return M
