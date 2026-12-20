import asyncio
import json
import sys
from importlib import metadata
from pathlib import Path

from lsprotocol import types
from pygls.lsp.client import LanguageClient

ECHO_AGENT = Path(__file__).with_name("echo_agent.py")
URI = "file:///example.py"
SOURCE = "# agentlsp: explain this call\n  run('🦆')\n"


async def exercise_server():
    client = LanguageClient("test", "0")
    diagnostics = asyncio.Queue()
    discussions = asyncio.Queue()

    @client.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    def publish(params: types.PublishDiagnosticsParams):
        diagnostics.put_nowait(params)

    @client.feature("agentlsp/openDiscussion")
    def discuss(params):
        discussions.put_nowait(params)

    async def actions(line, character=0):
        position = types.Position(line, character)
        return await client.text_document_code_action_async(
            types.CodeActionParams(
                text_document=types.TextDocumentIdentifier(URI),
                range=types.Range(position, position),
                context=types.CodeActionContext(diagnostics=[]),
            )
        )

    async def execute(command, *args):
        return await client.workspace_execute_command_async(
            types.ExecuteCommandParams(command, list(args))
        )

    def change(version, text):
        client.text_document_did_change(
            types.DidChangeTextDocumentParams(
                types.VersionedTextDocumentIdentifier(version, URI),
                [types.TextDocumentContentChangeWholeDocument(text)],
            )
        )

    server = Path(sys.executable).with_name("agentlsp")
    await client.start_io(str(server), "--", sys.executable, str(ECHO_AGENT))
    try:
        initialize_result = await client.initialize_async(
            types.InitializeParams(capabilities=types.ClientCapabilities())
        )
        assert initialize_result.server_info.version == metadata.version("agentlsp")
        client.initialized(types.InitializedParams())
        client.text_document_did_open(
            types.DidOpenTextDocumentParams(
                types.TextDocumentItem(URI, "python", 1, SOURCE)
            )
        )

        (ask,) = await actions(0)
        assert ask.title == "Ask Agent"
        assert diagnostics.empty()
        await execute(ask.command, *ask.arguments)

        result = await diagnostics.get()
        assert result.version == 1
        (answer,) = result.diagnostics
        assert answer.message == "Session 1, turn 1: explain this call → run('🦆')"
        assert answer.range == types.Range(types.Position(1, 2), types.Position(1, 11))
        assert answer.severity == types.DiagnosticSeverity.Information

        dismiss, discuss = await actions(1)
        assert dismiss.title == "Agent: Dismiss"
        assert discuss.title == "Agent: Continue discussion"
        await execute(discuss.command, *discuss.arguments)
        discussion = await discussions.get()
        assert discussion.uri == URI
        assert discussion.id == answer.data["id"]
        assert await execute("agentlsp.followUp", discussion.id, "Why?") == (
            "Session 1, turn 2: Why?"
        )

        await execute(dismiss.command, *dismiss.arguments)
        assert not (await diagnostics.get()).diagnostics
        await execute(ask.command, *ask.arguments)
        (answer,) = (await diagnostics.get()).diagnostics
        assert answer.message.startswith("Session 2, turn 1:")

        change(2, SOURCE.replace("run(", "other("))
        result = await diagnostics.get()
        assert result.version == 2
        assert not result.diagnostics
        assert (await actions(1))[0].title == "Ask Agent"

        change(3, SOURCE.replace("explain this call", "wait for an edit"))
        (ask,) = await actions(0)
        pending = asyncio.create_task(execute(ask.command, *ask.arguments))
        # Wait for the mock to be inside its ACP turn before invalidating it.
        assert await client._server.stderr.readline() == b"echo agent is waiting\n"
        change(4, SOURCE)
        assert await pending is None
        assert not (await diagnostics.get()).diagnostics

        (ask,) = await actions(0)
        await execute(ask.command, *ask.arguments)
        result = await diagnostics.get()
        assert result.version == 4
        assert result.diagnostics[0].message.startswith("Session 4, turn 1:")

        change(5, "a🦆é + b\nfoo()\n")
        assert not (await diagnostics.get()).diagnostics
        selection = {
            "start": {"line": 0, "character": 1},
            "end": {"line": 0, "character": 4},
        }
        await execute(
            "agentlsp.askSelection", URI, selection, "What is selected?", "stale"
        )
        await execute(
            "agentlsp.askSelection", URI, selection, "What is selected?", "🦆é"
        )
        (answer,) = (await diagnostics.get()).diagnostics
        assert answer.message == 'Session 5, turn 1: What is selected? → "🦆é"'
        assert answer.range == types.Range(types.Position(0, 1), types.Position(0, 4))
        assert not await actions(0, 4)
        assert [action.title for action in await actions(0, 1)] == [
            "Agent: Dismiss",
            "Agent: Continue discussion",
        ]

        change(6, "a🦆ø + b\nfoo()\n")
        result = await diagnostics.get()
        assert result.version == 6
        assert not result.diagnostics

        pending = asyncio.create_task(
            execute("agentlsp.askSelection", URI, selection, "wait for an edit", "🦆ø")
        )
        assert await client._server.stderr.readline() == b"echo agent is waiting\n"
        change(7, "a🐦ø + b\nfoo()\n")
        assert await pending is None
        result = await diagnostics.get()
        assert result.version == 7
        assert not result.diagnostics
    finally:
        await client.shutdown_async(None)
        client.exit(None)
        await client.stop()


def test_stdio_questions_and_annotations():
    async def run():
        await asyncio.wait_for(exercise_server(), timeout=10)

    asyncio.run(run())


async def exercise_configured_limits():
    client = LanguageClient("test", "0")
    diagnostics = asyncio.Queue()

    @client.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    def publish(params: types.PublishDiagnosticsParams):
        diagnostics.put_nowait(params)

    async def actions():
        position = types.Position(2, 0)
        return await client.text_document_code_action_async(
            types.CodeActionParams(
                text_document=types.TextDocumentIdentifier(URI),
                range=types.Range(position, position),
                context=types.CodeActionContext(diagnostics=[]),
            )
        )

    def change(version):
        client.text_document_did_change(
            types.DidChangeTextDocumentParams(
                types.VersionedTextDocumentIdentifier(version, URI),
                [types.TextDocumentContentChangeWholeDocument("".join(lines))],
            )
        )

    lines = [
        "outside before\n",
        "before\n",
        "# agentlsp: show context\n",
        "run()\n",
        "after\n",
        "outside after\n",
    ]
    server = Path(sys.executable).with_name("agentlsp")
    await client.start_io(
        str(server),
        "--max-reply-chars",
        "200",
        "--context-lines",
        "1",
        "--context-chars",
        "3",
        "--",
        sys.executable,
        str(ECHO_AGENT),
    )
    try:
        await client.initialize_async(
            types.InitializeParams(capabilities=types.ClientCapabilities())
        )
        client.initialized(types.InitializedParams())
        client.text_document_did_open(
            types.DidOpenTextDocumentParams(
                types.TextDocumentItem(URI, "python", 1, "".join(lines))
            )
        )
        (ask,) = await actions()
        await client.workspace_execute_command_async(
            types.ExecuteCommandParams(ask.command, ask.arguments)
        )
        (answer,) = (await diagnostics.get()).diagnostics
        assert json.loads(answer.message.split(": ", 1)[1]) == {
            "question": "show context",
            "preceding_code": "re\n",
            "target_line": "run()",
            "following_code": "aft",
        }

        text = "🦆" * 300
        reply = await client.workspace_execute_command_async(
            types.ExecuteCommandParams("agentlsp.followUp", [answer.data["id"], text])
        )
        assert reply == f"Session 1, turn 2: {text}"[:200]

        lines[0] = "changed outside the line budget\n"
        change(2)
        assert [action.title for action in await actions()] == [
            "Agent: Dismiss",
            "Agent: Continue discussion",
        ]
        assert diagnostics.empty()

        lines[1] = "changed before\n"
        change(3)
        assert [action.title for action in await actions()] == [
            "Agent: Dismiss",
            "Agent: Continue discussion",
        ]
        assert diagnostics.empty()

        lines[1] = "changed within the character budget\n"
        change(4)
        result = await diagnostics.get()
        assert result.version == 4
        assert not result.diagnostics
        assert [action.title for action in await actions()] == ["Ask Agent"]
    finally:
        await client.shutdown_async(None)
        client.exit(None)
        await client.stop()


def test_stdio_configured_limits_and_context_invalidation():
    async def run():
        await asyncio.wait_for(exercise_configured_limits(), timeout=10)

    asyncio.run(run())
