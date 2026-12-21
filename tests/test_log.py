import asyncio
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agentlsp import agent, log


@pytest.fixture(autouse=True)
def isolated_logger(monkeypatch):
    logger = logging.getLogger("agentlsp.logging-test")
    monkeypatch.setattr(log, "logger", logger)
    yield
    for handler in logger.handlers:
        handler.close()
    logger.handlers.clear()


def test_file_logging_appends_and_filters_levels(tmp_path, capsys):
    filename = tmp_path / "agentlsp.log"
    filename.write_text("previous run\n")
    log.configure("info", str(filename))
    log.logger.debug("hidden")
    log.logger.info("startup")
    log.configure("warning", str(filename))
    log.logger.info("also hidden")
    log.logger.warning("failure")

    text = filename.read_text()
    assert text.startswith("previous run\n")
    assert "INFO agentlsp.logging-test: startup" in text
    assert "WARNING agentlsp.logging-test: failure" in text
    assert "hidden" not in text
    assert capsys.readouterr() == ("", "")
    assert not log.logger.propagate
    assert len(log.logger.handlers) == 1


def test_default_stream_is_stderr(capsys):
    log.configure("warning", None)
    log.logger.debug("hidden")
    log.logger.warning("failure")
    output = capsys.readouterr()
    assert output.out == ""
    assert "WARNING agentlsp.logging-test: failure" in output.err
    assert "hidden" not in output.err


def test_failure_logs_stack_locations_without_exception_text(tmp_path):
    filename = tmp_path / "agentlsp.log"
    log.configure("debug", str(filename))
    try:
        raise ValueError("private prompt and response")
    except ValueError as error:
        log.failure("ACP turn", error)

    text = filename.read_text()
    assert "ACP turn failed (ValueError)" in text
    assert "test_log.py:" in text
    assert "in test_failure_logs_stack_locations_without_exception_text" in text
    assert "private prompt and response" not in text
    assert "raise ValueError" not in text


@pytest.mark.parametrize(
    "destination,level",
    [("file", "warning"), (None, "warning"), ("file", "error")],
)
def test_agent_stderr_is_forwarded_and_copied_once(
    tmp_path, capsysbinary, destination, level
):
    filename = tmp_path / "agentlsp.log"
    log.configure(level, str(filename) if destination else None)
    chunks = [b"first %s\n\xf0\x9f", b"\xa6\x86\nlast\xff"]
    stream = AsyncMock(spec=asyncio.StreamReader)
    stream.read.side_effect = [*chunks, b""]

    asyncio.run(log.copy_agent_stderr(stream))

    assert capsysbinary.readouterr() == (b"", b"".join(chunks))
    if destination:
        text = filename.read_text()
        if level == "warning":
            for message in ("first %s", "🦆", "last�"):
                assert text.count(f"ACP stderr: {message}") == 1
        else:
            assert text == ""
    else:
        assert not filename.exists()


def test_agent_stderr_logs_partial_output_before_eof(tmp_path, capsysbinary):
    filename = tmp_path / "agentlsp.log"
    log.configure("warning", str(filename))
    reads = 0

    async def read(size):
        nonlocal reads
        assert size == 4096
        reads += 1
        if reads == 1:
            return b"no newline"
        assert "ACP stderr: no newline" in filename.read_text()
        return b""

    stream = AsyncMock(spec=asyncio.StreamReader)
    stream.read.side_effect = read
    asyncio.run(log.copy_agent_stderr(stream))
    assert capsysbinary.readouterr() == (b"", b"no newline")


def test_agent_stderr_handles_long_lines_with_bounded_reads(tmp_path, capsysbinary):
    filename = tmp_path / "agentlsp.log"
    log.configure("warning", str(filename))
    data = b"x" * 200_000 + b"\n"

    async def run():
        stream = asyncio.StreamReader()
        stream.feed_data(data)
        stream.feed_eof()
        await log.copy_agent_stderr(stream)

    asyncio.run(run())
    assert capsysbinary.readouterr() == (b"", data)
    lines = filename.read_text().splitlines()
    assert len(lines) > 1
    assert max(len(line) for line in lines) < 5000
    assert sum(line.count("x") for line in lines) == 200_000


def test_agent_stderr_is_logged_even_when_forwarding_fails(tmp_path, monkeypatch):
    filename = tmp_path / "agentlsp.log"
    log.configure("warning", str(filename))

    class ClosedStderr:
        def write(self, text):
            raise BrokenPipeError

    monkeypatch.setattr(log.sys, "stderr", ClosedStderr())
    stream = AsyncMock(spec=asyncio.StreamReader)
    stream.read.side_effect = [b"launch failure", b""]
    asyncio.run(log.copy_agent_stderr(stream))
    assert "ACP stderr: launch failure" in filename.read_text()


@pytest.mark.parametrize(
    "fail_initialize,close_stderr", [(False, True), (True, True), (False, False)]
)
def test_agent_drains_stderr_during_shutdown_and_startup_failure(
    monkeypatch, tmp_path, capsysbinary, fail_initialize, close_stderr
):
    filename = tmp_path / "agentlsp.log"
    log.configure("warning", str(filename))

    async def run():
        stream = asyncio.StreamReader()
        initialize = AsyncMock(
            return_value=SimpleNamespace(protocol_version=agent.PROTOCOL_VERSION)
        )
        if fail_initialize:
            initialize.side_effect = OSError("initialization failed")
        connection = SimpleNamespace(initialize=initialize)

        @asynccontextmanager
        async def spawn(_client, *_command, env, transport_kwargs):
            assert env == {}
            assert transport_kwargs == {"stderr": asyncio.subprocess.PIPE}
            stream.feed_data(b"startup stderr\n")
            try:
                yield connection, SimpleNamespace(stderr=stream)
            finally:
                stream.feed_data(b"shutdown stderr\n")
                if close_stderr:
                    stream.feed_eof()

        monkeypatch.setattr(agent, "spawn_agent_process", spawn)
        client = agent.AcpAgent(["launcher"], 5)
        tasks = asyncio.all_tasks()
        try:
            if fail_initialize:
                with pytest.raises(agent.AgentError) as error:
                    await client.prompt("private prompt", "/")
                assert str(error.value) == "initialization failed"
            else:
                assert await client._connect() is connection
        finally:
            await client.close()
        assert asyncio.all_tasks() == tasks

    asyncio.run(asyncio.wait_for(run(), timeout=5))
    assert capsysbinary.readouterr() == (b"", b"startup stderr\nshutdown stderr\n")
    text = filename.read_text()
    assert text.count("ACP stderr: startup stderr") == 1
    assert text.count("ACP stderr: shutdown stderr") == 1
    assert "private prompt" not in text
