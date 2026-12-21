"""Deterministic ACP agent for integration tests and editor smoke tests."""

import asyncio
import json
import os
import sys
from itertools import count

from acp import PROTOCOL_VERSION, Agent, run_agent
from acp.schema import (
    AgentMessageChunk,
    DeniedOutcome,
    InitializeResponse,
    NewSessionResponse,
    PermissionOption,
    PromptResponse,
    TextContentBlock,
    ToolCallUpdate,
)


class EchoAgent(Agent):
    def __init__(self):
        self.ids = count(1)
        self.turns: dict[str, int] = {}
        self.blocked: dict[str, asyncio.Event] = {}

    def on_connect(self, connection):
        self.connection = connection

    async def initialize(self, protocol_version, client_capabilities=None, **kwargs):
        assert protocol_version == PROTOCOL_VERSION
        assert not client_capabilities.terminal
        assert not client_capabilities.fs.read_text_file
        assert not client_capabilities.fs.write_text_file
        return InitializeResponse(protocol_version=PROTOCOL_VERSION)

    async def new_session(self, cwd, **kwargs):
        id_ = str(next(self.ids))
        self.turns[id_] = 0
        return NewSessionResponse(session_id=id_)

    async def prompt(self, session_id, prompt, **kwargs):
        self.turns[session_id] += 1
        turn = self.turns[session_id]
        text = prompt[0].text
        if turn == 1:
            context = json.loads(text.split("\n", 1)[1])
            if context["question"] == "wait for an edit":
                cancelled = asyncio.Event()
                self.blocked[session_id] = cancelled
                print("echo agent is waiting", file=sys.stderr, flush=True)
                await cancelled.wait()
                del self.blocked[session_id]
                return PromptResponse(stop_reason="cancelled")
            if context["question"] == "show context":
                text = json.dumps(context, ensure_ascii=False)
            else:
                if "selection" in context:
                    code = json.dumps(context["selection"], ensure_ascii=False)
                else:
                    code = context["target_line"].strip()
                text = f"{context['question']} → {code}"
            permission = await self.connection.request_permission(
                session_id=session_id,
                tool_call=ToolCallUpdate(tool_call_id="test"),
                options=[
                    PermissionOption(
                        option_id="allow", name="Allow", kind="allow_once"
                    ),
                ],
            )
            assert isinstance(permission.outcome, DeniedOutcome)

        for chunk in (f"Session {session_id}, turn {turn}: ", text):
            await self.connection.session_update(
                session_id=session_id,
                update=AgentMessageChunk(content=TextContentBlock(text=chunk)),
            )
        return PromptResponse(stop_reason="end_turn")

    async def cancel(self, session_id, **kwargs):
        if session_id in self.blocked:
            self.blocked[session_id].set()


if __name__ == "__main__":
    for argument in sys.argv[1:]:
        if argument.startswith("--expect-env="):
            name, separator, value = argument.removeprefix("--expect-env=").partition(
                "="
            )
            assert os.environ.get(name) == (value if separator else None), (
                f"unexpected environment variable: {name}"
            )
    if "--stderr" in sys.argv:
        print("echo agent stderr", file=sys.stderr, flush=True)
    asyncio.run(run_agent(EchoAgent()))
