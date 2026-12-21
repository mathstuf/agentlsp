import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from acp.schema import AgentMessageChunk, TextContentBlock

from agentlsp import agent
from agentlsp.agent import TextClient


@pytest.mark.parametrize("limit", [None, 1, 5, 8_000])
def test_reply_limit_applies_across_chunks_and_counts_characters(limit):
    client = TextClient() if limit is None else TextClient(limit)
    expected_limit = 4_000 if limit is None else limit
    client.session_id = "answer"
    chunks = ["🦆é", "x" * 5_000, "z" * 5_000]

    async def stream():
        await client.session_update(
            "another-session",
            AgentMessageChunk(content=TextContentBlock(text="ignored")),
        )
        assert client.reply == ""
        accumulated = ""
        for chunk in chunks:
            accumulated += chunk
            await client.session_update(
                "answer", AgentMessageChunk(content=TextContentBlock(text=chunk))
            )
            assert client.reply == accumulated[:expected_limit]

    asyncio.run(stream())
    assert len(client.reply) == expected_limit


def test_reply_limits_and_buffers_are_independent_between_clients():
    first = TextClient(1)
    second = TextClient(3)
    first.session_id = second.session_id = "answer"
    update = AgentMessageChunk(content=TextContentBlock(text="abcd"))

    async def stream():
        await first.session_update("answer", update)
        assert second.reply == ""
        await second.session_update("answer", update)

    asyncio.run(stream())
    assert first.reply == "a"
    assert second.reply == "abc"


@pytest.mark.parametrize(
    "names,expected",
    [
        ((), {}),
        (("XDG_RUNTIME_DIR",), {"XDG_RUNTIME_DIR": "/runtime with spaces/🦆"}),
        (("AGENTLSP_TEST_MISSING",), {}),
        (
            ("XDG_RUNTIME_DIR", "AGENTLSP_TEST_EMPTY", "XDG_RUNTIME_DIR"),
            {"XDG_RUNTIME_DIR": "/runtime with spaces/🦆", "AGENTLSP_TEST_EMPTY": ""},
        ),
    ],
)
def test_launcher_receives_only_selected_environment_additions(
    monkeypatch, names, expected
):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/runtime with spaces/🦆")
    monkeypatch.setenv("AGENTLSP_TEST_EMPTY", "")
    monkeypatch.setenv("AGENTLSP_TEST_UNSELECTED", "not forwarded")
    monkeypatch.delenv("AGENTLSP_TEST_MISSING", raising=False)
    calls = []

    async def run():
        stream = asyncio.StreamReader()
        stream.feed_eof()
        connection = SimpleNamespace(
            initialize=AsyncMock(
                return_value=SimpleNamespace(protocol_version=agent.PROTOCOL_VERSION)
            )
        )

        @asynccontextmanager
        async def spawn(_client, *command, env, transport_kwargs):
            calls.append(env)
            assert command == ("launcher", "--option")
            assert env == expected
            assert transport_kwargs == {"stderr": asyncio.subprocess.PIPE}
            yield connection, SimpleNamespace(stderr=stream)

        monkeypatch.setattr(agent, "spawn_agent_process", spawn)
        client = agent.AcpAgent(["launcher", "--option"], 5, agent_env=names)
        try:
            assert await client._connect() is connection
        finally:
            await client.close()

    asyncio.run(run())
    assert calls == [expected]
