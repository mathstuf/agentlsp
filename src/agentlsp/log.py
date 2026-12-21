"""Application-only logging, separate from LSP and ACP wire traffic."""

import logging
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
