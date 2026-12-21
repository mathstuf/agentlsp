import logging

import pytest

from agentlsp import log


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
