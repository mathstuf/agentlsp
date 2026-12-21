"""A text-only ACP client with one active turn at a time."""

import asyncio
import os
from dataclasses import dataclass
from time import monotonic

from acp import PROTOCOL_VERSION, Client, RequestError, spawn_agent_process
from acp.client.connection import ClientSideConnection
from acp.schema import (
    AgentMessageChunk,
    ClientCapabilities,
    DeniedOutcome,
    RequestPermissionResponse,
    TextContentBlock,
)

from .log import copy_agent_stderr, failure, logger

DEFAULT_MAX_REPLY_CHARS = 4_000


class AgentError(Exception):
    """An ACP operation failed."""


class TextClient(Client):
    def __init__(self, max_reply_chars: int = DEFAULT_MAX_REPLY_CHARS):
        self.max_reply_chars = max_reply_chars
        self.session_id: str | None = None
        self.reply = ""

    async def request_permission(self, session_id, tool_call, options, **kwargs):
        logger.debug("ACP permission request denied")
        return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))

    async def session_update(self, session_id, update, **kwargs):
        if (
            session_id == self.session_id
            and isinstance(update, AgentMessageChunk)
            and isinstance(update.content, TextContentBlock)
        ):
            remaining = self.max_reply_chars - len(self.reply)
            self.reply += update.content.text[:remaining]


@dataclass(frozen=True)
class Session:
    connection: ClientSideConnection
    id: str


class AcpAgent:
    def __init__(
        self,
        command: list[str],
        timeout: float,
        *,
        agent_env: tuple[str, ...] = (),
        max_reply_chars: int = DEFAULT_MAX_REPLY_CHARS,
    ):
        self.command = command
        self.timeout = timeout
        self.agent_env = agent_env
        self.client = TextClient(max_reply_chars)
        self._turn_lock = asyncio.Lock()
        self._process: asyncio.Task | None = None
        self._ready: asyncio.Future[ClientSideConnection] | None = None

    async def _run_process(self, ready: asyncio.Future[ClientSideConnection]):
        stderr_task = None
        try:
            logger.info("ACP subprocess starting")
            async with spawn_agent_process(
                self.client,
                *self.command,
                # The SDK merges explicit additions into its filtered defaults.
                env={
                    name: os.environ[name]
                    for name in self.agent_env
                    if name in os.environ
                },
                transport_kwargs={"stderr": asyncio.subprocess.PIPE},
            ) as (connection, process):
                assert process.stderr is not None
                stderr_task = asyncio.create_task(copy_agent_stderr(process.stderr))
                logger.debug("ACP initialize requested protocol=%s", PROTOCOL_VERSION)
                response = await connection.initialize(
                    protocol_version=PROTOCOL_VERSION,
                    client_capabilities=ClientCapabilities(),
                )
                if response.protocol_version != PROTOCOL_VERSION:
                    logger.warning(
                        "ACP protocol mismatch expected=%s received=%s",
                        PROTOCOL_VERSION,
                        response.protocol_version,
                    )
                    raise AgentError("the configured agent does not support ACP v1")
                ready.set_result(connection)
                logger.info("ACP initialized protocol=%s", response.protocol_version)
                # Owning the context in this task also cleans up on LSP stdin EOF.
                await asyncio.Future()
        except asyncio.CancelledError:
            logger.debug("ACP subprocess owner cancelled")
            ready.cancel()
            raise
        except Exception as error:
            failure("ACP connection", error)
            if not ready.done():
                ready.set_exception(error)
            else:
                raise
        finally:
            if stderr_task is not None:
                try:
                    # Keep draining during transport shutdown, including its final output.
                    async with asyncio.timeout(1):
                        await asyncio.shield(stderr_task)
                except TimeoutError:
                    logger.debug("ACP stderr drain timed out")
                except OSError as error:
                    failure("ACP stderr", error)
                finally:
                    stderr_task.cancel()
                    await asyncio.gather(stderr_task, return_exceptions=True)

    async def close(self):
        process, self._process = self._process, None
        self._ready = None
        if process is not None:
            logger.debug("ACP subprocess closing")
            process.cancel()
            await asyncio.gather(process, return_exceptions=True)

    async def _connect(self) -> ClientSideConnection:
        if self._ready is None:
            self._ready = asyncio.get_running_loop().create_future()
            self._process = asyncio.create_task(self._run_process(self._ready))
        return await asyncio.shield(self._ready)

    async def prompt(
        self, text: str, cwd: str, session: Session | None = None
    ) -> tuple[Session, str]:
        started = monotonic()
        logger.debug("ACP turn queued follow_up=%s", session is not None)
        async with self._turn_lock:
            try:
                async with asyncio.timeout(self.timeout):
                    connection = await self._connect()
                    if session is None:
                        logger.debug("ACP session creation requested cwd=%r", cwd)
                        response = await connection.new_session(cwd=cwd, mcp_servers=[])
                        session = Session(connection, response.session_id)
                        logger.debug("ACP session created")
                    elif session.connection is not connection:
                        logger.warning("ACP session rejected: agent restarted")
                        raise AgentError("the agent restarted; ask the question again")

                    logger.debug("ACP prompt started")
                    reply = await self._prompt_session(session, text)
                    logger.info(
                        "ACP turn completed elapsed=%.3fs reply_chars=%d",
                        monotonic() - started,
                        len(reply),
                    )
                    return session, reply
            except TimeoutError:
                logger.warning("ACP turn timed out timeout=%s", self.timeout)
                await self.close()
                raise AgentError("the agent timed out") from None
            except AgentError:
                logger.warning("ACP turn rejected")
                raise
            except Exception as error:
                failure("ACP turn", error)
                await self.close()
                raise AgentError(str(error) or type(error).__name__) from error

    async def _prompt_session(self, session: Session, text: str) -> str:
        self.client.session_id = session.id
        self.client.reply = ""
        turn = asyncio.create_task(
            session.connection.prompt(
                session_id=session.id, prompt=[TextContentBlock(text=text)]
            )
        )
        try:
            response = await asyncio.shield(turn)
            reply = self.client.reply.strip()
            if response.stop_reason != "end_turn":
                logger.warning("ACP prompt stopped reason=%s", response.stop_reason)
                raise AgentError(f"the agent stopped: {response.stop_reason}")
            if not reply:
                logger.warning("ACP prompt returned no text")
                raise AgentError("the agent returned no text")
            return reply
        except asyncio.CancelledError:
            logger.debug("ACP prompt cancelled")
            try:
                async with asyncio.timeout(1):
                    await session.connection.cancel(session_id=session.id)
                    # Do not collect late chunks as part of the next turn.
                    await asyncio.shield(turn)
            except (RequestError, OSError, EOFError):
                await self.close()
            raise
        finally:
            if not turn.done():
                turn.cancel()
            self.client.session_id = None
            self.client.reply = ""
