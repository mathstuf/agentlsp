"""A text-only ACP client with one active turn at a time."""

import asyncio
from dataclasses import dataclass

from acp import PROTOCOL_VERSION, Client, RequestError, spawn_agent_process
from acp.client.connection import ClientSideConnection
from acp.schema import (
    AgentMessageChunk,
    ClientCapabilities,
    DeniedOutcome,
    RequestPermissionResponse,
    TextContentBlock,
)

DEFAULT_MAX_REPLY_CHARS = 4_000


class AgentError(Exception):
    """An ACP operation failed."""


class TextClient(Client):
    def __init__(self, max_reply_chars: int = DEFAULT_MAX_REPLY_CHARS):
        self.max_reply_chars = max_reply_chars
        self.session_id: str | None = None
        self.reply = ""

    async def request_permission(self, session_id, tool_call, options, **kwargs):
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
        max_reply_chars: int = DEFAULT_MAX_REPLY_CHARS,
    ):
        self.command = command
        self.timeout = timeout
        self.client = TextClient(max_reply_chars)
        self._turn_lock = asyncio.Lock()
        self._process: asyncio.Task | None = None
        self._ready: asyncio.Future[ClientSideConnection] | None = None

    async def _run_process(self, ready: asyncio.Future[ClientSideConnection]):
        try:
            async with spawn_agent_process(
                self.client, *self.command, transport_kwargs={"stderr": None}
            ) as (connection, _):
                response = await connection.initialize(
                    protocol_version=PROTOCOL_VERSION,
                    client_capabilities=ClientCapabilities(),
                )
                if response.protocol_version != PROTOCOL_VERSION:
                    raise AgentError("the configured agent does not support ACP v1")
                ready.set_result(connection)
                # Owning the context in this task also cleans up on LSP stdin EOF.
                await asyncio.Future()
        except asyncio.CancelledError:
            ready.cancel()
            raise
        except Exception as error:
            if not ready.done():
                ready.set_exception(error)
            else:
                raise

    async def close(self):
        process, self._process = self._process, None
        self._ready = None
        if process is not None:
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
        async with self._turn_lock:
            try:
                async with asyncio.timeout(self.timeout):
                    connection = await self._connect()
                    if session is None:
                        response = await connection.new_session(cwd=cwd, mcp_servers=[])
                        session = Session(connection, response.session_id)
                    elif session.connection is not connection:
                        raise AgentError("the agent restarted; ask the question again")

                    return session, await self._prompt_session(session, text)
            except TimeoutError:
                await self.close()
                raise AgentError("the agent timed out") from None
            except AgentError:
                raise
            except Exception as error:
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
                raise AgentError(f"the agent stopped: {response.stop_reason}")
            if not reply:
                raise AgentError("the agent returned no text")
            return reply
        except asyncio.CancelledError:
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
