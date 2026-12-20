import asyncio

import pytest
from acp.schema import AgentMessageChunk, TextContentBlock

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
