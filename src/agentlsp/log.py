"""Diagnostic logging, separate from LSP and ACP wire traffic."""

import asyncio
import codecs
import logging
import sys
import traceback

LEVELS = ("debug", "info", "warning", "error")
logger = logging.getLogger("agentlsp")


def configure(level: str, filename: str | None):
    if filename:
        handler = logging.FileHandler(filename, encoding="utf-8")
    else:
        handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(process)d] %(levelname)s %(name)s: %(message)s"
        )
    )
    for previous in logger.handlers[:]:
        logger.removeHandler(previous)
        previous.close()
    logger.addHandler(handler)
    logger.setLevel(level.upper())
    # Protocol libraries can log complete messages, including source and replies.
    logger.propagate = False


def failure(stage: str, error: Exception):
    logger.error("%s failed (%s)", stage, type(error).__name__)
    # Exception messages can contain agent responses or echoed prompt text.
    frames = traceback.extract_tb(error.__traceback__)
    logger.debug(
        "%s traceback: %s",
        stage,
        " -> ".join(
            f"{frame.filename}:{frame.lineno} in {frame.name}" for frame in frames
        ),
    )


def _log_agent_stderr(text: str):
    # stderr was already forwarded; a stream handler would duplicate it.
    if any(isinstance(handler, logging.FileHandler) for handler in logger.handlers):
        for line in text.splitlines():
            logger.warning("ACP stderr: %s", line)


async def copy_agent_stderr(stream: asyncio.StreamReader):
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    try:
        # Bounded reads also handle long lines and output without a newline.
        while data := await stream.read(4096):
            text = decoder.decode(data)
            try:
                output = getattr(sys.stderr, "buffer", None)
                if output is not None:
                    output.write(data)
                else:
                    sys.stderr.write(text)
                sys.stderr.flush()
            except (OSError, ValueError):
                # A closed editor stderr must not prevent draining the agent.
                pass
            _log_agent_stderr(text)
    finally:
        _log_agent_stderr(decoder.decode(b"", final=True))
