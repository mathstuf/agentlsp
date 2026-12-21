import asyncio
import sys
from pathlib import Path

from lsprotocol import types
from pygls.lsp.client import LanguageClient


async def exercise_logging(filename):
    client = LanguageClient("logging-test", "0")
    diagnostics = asyncio.Queue()
    uri = "file:///example.py"
    source = "# agentlsp: private_question\nprivate_source()\nother_line()\n"

    @client.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    def publish(params: types.PublishDiagnosticsParams):
        diagnostics.put_nowait(params)

    async def actions(line=0, only=None):
        position = types.Position(line, 0)
        return await client.text_document_code_action_async(
            types.CodeActionParams(
                text_document=types.TextDocumentIdentifier(uri),
                range=types.Range(position, position),
                context=types.CodeActionContext(diagnostics=[], only=only),
            )
        )

    server = Path(sys.executable).with_name("agentlsp")
    await client.start_io(
        str(server),
        "--log-level",
        "debug",
        "--log-file",
        str(filename),
        "--",
        sys.executable,
        str(Path(__file__).with_name("echo_agent.py")),
        "private-launch-argument",
        "--stderr",
    )
    try:
        await client.initialize_async(
            types.InitializeParams(capabilities=types.ClientCapabilities())
        )
        client.initialized(types.InitializedParams())
        assert not await actions()
        client.text_document_did_open(
            types.DidOpenTextDocumentParams(
                types.TextDocumentItem(uri, "python", 1, source)
            )
        )
        assert not await actions(only=["refactor"])
        assert not await actions(line=2)
        (ask,) = await actions()
        await client.workspace_execute_command_async(
            types.ExecuteCommandParams(ask.command, ask.arguments)
        )
        assert await client._server.stderr.readline() == b"echo agent stderr\n"
        (answer,) = (await diagnostics.get()).diagnostics
        assert answer.message == (
            "Session 1, turn 1: private_question → private_source()"
        )
    finally:
        await client.shutdown_async(None)
        client.exit(None)
        await client.stop()


def test_stdio_logging_explains_missing_actions_without_logging_content(tmp_path):
    filename = tmp_path / "server log.txt"

    async def run():
        await asyncio.wait_for(exercise_logging(filename), timeout=10)

    asyncio.run(run())
    text = filename.read_text()
    for event in (
        "server starting",
        "LSP initialized",
        "document opened",
        "code actions requested",
        "code actions skipped: document not open",
        "code actions skipped: action kind excluded",
        "question rejected line=2: no question directive",
        "code actions question_found=False",
        "code actions returned count=0",
        "code actions question_found=True",
        "code actions returned count=1",
        "ACP subprocess starting",
        "ACP stderr: echo agent stderr",
        "ACP initialized",
        "ACP session created",
        "ACP turn completed",
        "answer published",
        "LSP shutdown",
    ):
        assert event in text
    for private in (
        "private_question",
        "private_source",
        "private-launch-argument",
        "other_line",
        "Session 1, turn 1",
    ):
        assert private not in text
