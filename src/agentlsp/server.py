"""Language Server Protocol entry point for agentlsp."""

import argparse
import asyncio
import math
import os
from dataclasses import dataclass
from importlib import metadata
from urllib.parse import unquote
from uuid import uuid4

from lsprotocol import types
from pygls.lsp.server import LanguageServer

from .agent import AcpAgent, AgentError, Session
from .questions import MAX_QUESTION_CHARS, Question, question_at

ACTION_KIND = "quickfix.agentlsp"
ASK = "agentlsp.ask"
DISMISS = "agentlsp.dismiss"
DISCUSS = "agentlsp.discuss"
FOLLOW_UP = "agentlsp.followUp"


@dataclass
class Annotation:
    uri: str
    question: Question
    task: asyncio.Task | None
    answer: str | None = None
    session: Session | None = None


class AgentServer(LanguageServer):
    def __init__(self, agent: AcpAgent, cwd: str | None):
        super().__init__("agentlsp", metadata.version("agentlsp"))
        self.agent = agent
        self.agent_cwd = cwd
        self.annotations: dict[str, Annotation] = {}
        self.jobs: set[asyncio.Task] = set()

    def document(self, uri):
        # Only use text sent by the editor; pygls otherwise falls back to disk.
        return self.workspace.text_documents.get(unquote(uri))

    def cwd(self) -> str:
        return self.agent_cwd or self.workspace.root_path or os.getcwd()

    def publish(self, uri: str):
        document = self.document(uri)
        diagnostics = []
        if document is not None:
            for id_, annotation in self.annotations.items():
                if annotation.uri != uri or annotation.answer is None:
                    continue
                question = annotation.question
                line = question.target_line
                start = len(question.target) - len(question.target.lstrip())
                diagnostics.append(
                    types.Diagnostic(
                        range=types.Range(
                            start=document.position_to_client_units(
                                types.Position(line, start)
                            ),
                            end=document.position_to_client_units(
                                types.Position(line, len(question.target))
                            ),
                        ),
                        message=annotation.answer,
                        severity=types.DiagnosticSeverity.Information,
                        source="agentlsp",
                        data={"id": id_},
                    )
                )
        self.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(
                uri=uri,
                version=document.version if document is not None else None,
                diagnostics=diagnostics,
            )
        )

    def remove(self, id_: str):
        annotation = self.annotations.pop(id_, None)
        if annotation is not None and annotation.task is not None:
            annotation.task.cancel()

    def warn(self, message: str):
        self.window_show_message(
            types.ShowMessageParams(
                type=types.MessageType.Warning, message=f"agentlsp: {message}"
            )
        )

    def action(
        self, title: str, name: str, *arguments
    ) -> types.CodeAction | types.Command:
        command = types.Command(title=title, command=name, arguments=list(arguments))
        text_document = self.client_capabilities.text_document
        capabilities = text_document.code_action if text_document else None
        if capabilities and capabilities.code_action_literal_support:
            return types.CodeAction(title=title, kind=ACTION_KIND, command=command)
        return command


def create_server(command: list[str], cwd: str | None, timeout: float) -> AgentServer:
    server = AgentServer(AcpAgent(command, timeout), cwd)

    @server.feature(
        types.TEXT_DOCUMENT_CODE_ACTION,
        types.CodeActionOptions(code_action_kinds=[ACTION_KIND]),
    )
    def code_actions(params: types.CodeActionParams):
        if params.context.only and not any(
            ACTION_KIND == kind or ACTION_KIND.startswith(f"{kind}.")
            for kind in params.context.only
        ):
            return []
        uri = params.text_document.uri
        document = server.document(uri)
        if document is None:
            return []
        line = params.range.start.line
        lines = document.lines
        question = question_at(lines, line) or question_at(lines, line - 1)
        if question is None:
            return []
        for id_, annotation in server.annotations.items():
            if annotation.uri == uri and annotation.question == question:
                if annotation.answer is None:
                    return []
                return [
                    server.action("Agent: Dismiss", DISMISS, id_),
                    server.action("Agent: Continue discussion", DISCUSS, id_),
                ]
        return [
            server.action(
                "Ask Agent", ASK, uri, question.comment_line, document.version
            )
        ]

    @server.command(ASK)
    async def ask(uri: str, line: int, version: int):
        document = server.document(uri)
        if document is None or document.version != version:
            server.warn("the buffer changed; invoke Ask Agent again")
            return
        question = question_at(document.lines, line)
        if question is None or any(
            annotation.uri == uri and annotation.question == question
            for annotation in server.annotations.values()
        ):
            return

        id_ = uuid4().hex
        task = asyncio.current_task()
        server.jobs.add(task)
        annotation = Annotation(uri, question, task)
        server.annotations[id_] = annotation
        try:
            session, answer = await server.agent.prompt(question.prompt(), server.cwd())
            if id_ in server.annotations:
                annotation.session = session
                annotation.answer = answer
                server.publish(uri)
        except AgentError as error:
            server.warn(str(error))
        except asyncio.CancelledError:
            # Complete pygls's executeCommand request when an edit cancels the turn.
            return
        finally:
            annotation.task = None
            server.jobs.discard(task)
            if annotation.answer is None:
                server.annotations.pop(id_, None)

    @server.command(DISMISS)
    def dismiss(id_: str):
        annotation = server.annotations.get(id_)
        if annotation is not None:
            server.remove(id_)
            server.publish(annotation.uri)

    @server.command(DISCUSS)
    def discuss(id_: str):
        annotation = server.annotations.get(id_)
        if annotation is not None and annotation.answer is not None:
            server.protocol.notify(
                "agentlsp/openDiscussion", {"id": id_, "uri": annotation.uri}
            )

    @server.command(FOLLOW_UP)
    async def follow_up(id_: str, text: str):
        annotation = server.annotations.get(id_)
        if annotation is None or annotation.session is None:
            server.warn("the annotation is no longer available")
            return
        if annotation.task is not None:
            server.warn("a follow-up is already in progress")
            return
        if not 0 < len(text := text.strip()) <= MAX_QUESTION_CHARS:
            server.warn(f"enter a follow-up of 1–{MAX_QUESTION_CHARS} characters")
            return

        task = asyncio.current_task()
        server.jobs.add(task)
        annotation.task = task
        try:
            _, answer = await server.agent.prompt(
                text, server.cwd(), annotation.session
            )
            return answer if id_ in server.annotations else None
        except AgentError as error:
            server.warn(str(error))
        except asyncio.CancelledError:
            return None
        finally:
            annotation.task = None
            server.jobs.discard(task)

    @server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
    def did_change(params: types.DidChangeTextDocumentParams):
        uri = params.text_document.uri
        document = server.document(uri)
        if document is None:
            return
        lines = document.lines
        stale = [
            id_
            for id_, annotation in server.annotations.items()
            if annotation.uri == uri
            and question_at(lines, annotation.question.comment_line)
            != annotation.question
        ]
        for id_ in stale:
            server.remove(id_)
        if stale:
            server.publish(uri)

    @server.feature(types.TEXT_DOCUMENT_DID_CLOSE)
    def did_close(params: types.DidCloseTextDocumentParams):
        uri = params.text_document.uri
        for id_ in [id_ for id_, item in server.annotations.items() if item.uri == uri]:
            server.remove(id_)
        server.publish(uri)

    @server.feature(types.SHUTDOWN)
    async def shutdown(*_):
        jobs = list(server.jobs)
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await server.agent.close()

    return server


def main():
    parser = argparse.ArgumentParser(
        description="Serve agentlsp over stdio using a configured ACP subprocess."
    )
    parser.add_argument(
        "--agent-cwd", help="absolute session directory as seen by the agent"
    )
    parser.add_argument(
        "--timeout", type=float, default=45, help="seconds per ACP turn (default: 45)"
    )
    parser.add_argument(
        "agent", nargs=argparse.REMAINDER, help="ACP agent launch argv, after --"
    )
    args = parser.parse_args()
    command = args.agent[1:] if args.agent[:1] == ["--"] else args.agent
    if not command:
        parser.error("provide an ACP agent launch command after --")
    if args.agent_cwd is not None and not os.path.isabs(args.agent_cwd):
        parser.error("--agent-cwd must be absolute")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be positive and finite")
    create_server(command, args.agent_cwd, args.timeout).start_io()
