import sys
from unittest.mock import Mock

import pytest

from agentlsp import server
from agentlsp.questions import ContextLimits


@pytest.mark.parametrize(
    "options,reply_chars,context_limits",
    [
        ([], 4_000, ContextLimits()),
        (
            [
                "--max-reply-chars",
                "8_000",
                "--context-lines",
                "8",
                "--context-chars",
                "2_000",
            ],
            8_000,
            ContextLimits(lines=8, chars=2_000),
        ),
        (
            ["--max-reply-chars", "1", "--context-lines", "0", "--context-chars", "0"],
            1,
            ContextLimits(lines=0, chars=0),
        ),
    ],
)
def test_main_passes_limits_to_the_server(
    monkeypatch, options, reply_chars, context_limits
):
    create = Mock()
    monkeypatch.setattr(server, "create_server", create)
    monkeypatch.setattr(server, "configure", Mock())
    monkeypatch.setattr(
        sys, "argv", ["agentlsp", *options, "--", "agent", "--agent-option"]
    )
    server.main()
    create.assert_called_once_with(
        ["agent", "--agent-option"],
        None,
        45,
        agent_env=(),
        max_reply_chars=reply_chars,
        context_limits=context_limits,
    )
    create.return_value.start_io.assert_called_once_with()


@pytest.mark.parametrize(
    "names",
    [[], ["XDG_RUNTIME_DIR"], ["XDG_RUNTIME_DIR", "XDG_RUNTIME_DIR"]],
)
def test_main_passes_selected_environment_names(monkeypatch, names):
    create = Mock()
    monkeypatch.setattr(server, "create_server", create)
    monkeypatch.setattr(server, "configure", Mock())
    options = [option for name in names for option in ("--agent-env", name)]
    monkeypatch.setattr(
        sys,
        "argv",
        ["agentlsp", *options, "--", "agent", "--agent-env", "agent-option"],
    )
    server.main()
    create.assert_called_once_with(
        ["agent", "--agent-env", "agent-option"],
        None,
        45,
        agent_env=tuple(names),
        max_reply_chars=4_000,
        context_limits=ContextLimits(),
    )


def test_create_server_configures_agent_environment():
    names = "XDG_RUNTIME_DIR"
    instance = server.create_server(["agent"], None, 45, agent_env=names)
    assert instance.agent.agent_env == names


@pytest.mark.parametrize("name", ["", "NAME=value", "BAD\0NAME"])
def test_main_rejects_invalid_environment_names(monkeypatch, capsys, name):
    monkeypatch.setattr(sys, "argv", ["agentlsp", "--agent-env", name, "--", "agent"])
    with pytest.raises(SystemExit) as error:
        server.main()
    assert error.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == (
        "agentlsp: error: --agent-env requires a nonempty variable name without '=' or NUL"
    )


def test_main_configures_logging_before_starting_server(monkeypatch, tmp_path):
    filename = str(tmp_path / "agentlsp.log")
    configure = Mock()
    create = Mock()
    monkeypatch.setattr(server, "configure", configure)
    monkeypatch.setattr(server, "create_server", create)
    monkeypatch.setattr(
        sys,
        "argv",
        ["agentlsp", "--log-level", "debug", "--log-file", filename, "--", "agent"],
    )

    def create_server(*args, **kwargs):
        configure.assert_called_once_with("debug", filename)
        return Mock()

    create.side_effect = create_server
    server.main()
    create.assert_called_once()


def test_main_reports_unwritable_log_file(monkeypatch, tmp_path, capsys):
    filename = tmp_path / "missing" / "agentlsp.log"
    monkeypatch.setattr(
        sys, "argv", ["agentlsp", "--log-file", str(filename), "--", "agent"]
    )
    with pytest.raises(SystemExit) as exit_info:
        server.main()
    assert exit_info.value.code == 2
    assert "agentlsp: error: cannot open log file:" in capsys.readouterr().err


@pytest.mark.parametrize(
    "option,value,error",
    [
        ("--max-reply-chars", "0", "--max-reply-chars must be positive"),
        ("--max-reply-chars", "-1", "--max-reply-chars must be positive"),
        ("--context-lines", "-1", "--context-lines must be nonnegative"),
        ("--context-chars", "-1", "--context-chars must be nonnegative"),
        (
            "--log-level",
            "verbose",
            "argument --log-level: invalid choice: 'verbose' (choose from 'debug', 'info', 'warning', 'error')",
        ),
        (
            "--max-reply-chars",
            "1.5",
            "argument --max-reply-chars: invalid int value: '1.5'",
        ),
        (
            "--context-lines",
            "nan",
            "argument --context-lines: invalid int value: 'nan'",
        ),
        (
            "--context-chars",
            "infinity",
            "argument --context-chars: invalid int value: 'infinity'",
        ),
    ],
)
def test_main_rejects_invalid_limits(monkeypatch, capsys, option, value, error):
    monkeypatch.setattr(sys, "argv", ["agentlsp", option, value, "--", "agent"])
    with pytest.raises(SystemExit) as exit_info:
        server.main()
    assert exit_info.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == f"agentlsp: error: {error}"
