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

from .agent import DEFAULT_MAX_REPLY_CHARS, AcpAgent, AgentError, Session
from .log import LEVELS, configure, logger
from .questions import (
    DEFAULT_CONTEXT_LIMITS,
    MAX_QUESTION_CHARS,
    MAX_SELECTION_CHARS,
    ContextLimits,
    Question,
    SelectionQuestion,
    question_at,
    selection_text,
)

ACTION_KIND = "quickfix.agentlsp"
ASK = "agentlsp.ask"
ASK_SELECTION = "agentlsp.askSelection"
DISMISS = "agentlsp.dismiss"
DISCUSS = "agentlsp.discuss"
FOLLOW_UP = "agentlsp.followUp"


@dataclass
class Annotation:
    uri: str
    question: Question | SelectionQuestion
    range: types.Range
    task: asyncio.Task | None
    answer: str | None = None
    session: Session | None = None


class AgentServer(LanguageServer):
    def __init__(self, agent: AcpAgent, cwd: str | None):
        # ALE code actions and Neovim can both send updates for the same edit.
        super().__init__(
            "agentlsp",
            metadata.version("agentlsp"),
            text_document_sync_kind=types.TextDocumentSyncKind.Full,
        )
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
                diagnostics.append(
                    types.Diagnostic(
                        range=annotation.range,
                        message=annotation.answer,
                        severity=types.DiagnosticSeverity.Information,
                        source="agentlsp",
                        data={"id": id_},
                    )
                )
        logger.debug("publish diagnostics uri=%r count=%d", uri, len(diagnostics))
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

    async def answer(
        self, uri: str, question: Question | SelectionQuestion, range_: types.Range
    ):
        if any(
            annotation.uri == uri
            and annotation.range == range_
            and annotation.question == question
            for annotation in self.annotations.values()
        ):
            logger.debug("answer skipped: duplicate annotation uri=%r", uri)
            return

        id_ = uuid4().hex
        task = asyncio.current_task()
        self.jobs.add(task)
        annotation = Annotation(uri, question, range_, task)
        self.annotations[id_] = annotation
        logger.info("answer started annotation=%s uri=%r", id_, uri)
        try:
            session, answer = await self.agent.prompt(question.prompt(), self.cwd())
            if id_ in self.annotations:
                annotation.session = session
                annotation.answer = answer
                self.publish(uri)
                logger.info("answer published annotation=%s", id_)
        except AgentError as error:
            logger.warning("answer failed annotation=%s", id_)
            self.warn(str(error))
        except asyncio.CancelledError:
            logger.info("answer cancelled annotation=%s", id_)
            # Complete pygls's executeCommand request when an edit cancels the turn.
            return
        finally:
            annotation.task = None
            self.jobs.discard(task)
            if annotation.answer is None:
                self.annotations.pop(id_, None)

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


def intersects(annotation: types.Range, requested: types.Range) -> bool:
    start = (annotation.start.line, annotation.start.character)
    end = (annotation.end.line, annotation.end.character)
    cursor = (requested.start.line, requested.start.character)
    if requested.start == requested.end:
        return start <= cursor < end
    return start < (requested.end.line, requested.end.character) and cursor < end


def create_server(
    command: list[str],
    cwd: str | None,
    timeout: float,
    *,
    agent_env: tuple[str, ...] = (),
    max_reply_chars: int = DEFAULT_MAX_REPLY_CHARS,
    context_limits: ContextLimits = DEFAULT_CONTEXT_LIMITS,
) -> AgentServer:
    server = AgentServer(
        AcpAgent(
            command, timeout, agent_env=agent_env, max_reply_chars=max_reply_chars
        ),
        cwd,
    )

    @server.feature(types.INITIALIZED)
    def initialized(_params: types.InitializedParams):
        logger.info(
            "LSP initialized workspace=%r agent_cwd=%r",
            server.workspace.root_path,
            server.cwd(),
        )

    @server.feature(types.TEXT_DOCUMENT_DID_OPEN)
    def did_open(params: types.DidOpenTextDocumentParams):
        document = params.text_document
        logger.debug(
            "document opened uri=%r language=%r version=%s",
            document.uri,
            document.language_id,
            document.version,
        )

    @server.feature(
        types.TEXT_DOCUMENT_CODE_ACTION,
        types.CodeActionOptions(code_action_kinds=[ACTION_KIND]),
    )
    def code_actions(params: types.CodeActionParams):
        logger.debug(
            "code actions requested uri=%r line=%d character=%d only=%r",
            params.text_document.uri,
            params.range.start.line + 1,
            params.range.start.character,
            params.context.only,
        )
        if params.context.only and not any(
            ACTION_KIND == kind or ACTION_KIND.startswith(f"{kind}.")
            for kind in params.context.only
        ):
            logger.debug("code actions skipped: action kind excluded")
            return []
        uri = params.text_document.uri
        document = server.document(uri)
        if document is None:
            logger.debug("code actions skipped: document not open")
            return []
        line = params.range.start.line
        lines = document.lines
        question = question_at(lines, line, context_limits) or question_at(
            lines, line - 1, context_limits
        )
        logger.debug(
            "code actions question_found=%s document_version=%s",
            question is not None,
            document.version,
        )
        matching = [
            (id_, item)
            for id_, item in server.annotations.items()
            if item.uri == uri
            and (
                item.question == question
                or (
                    isinstance(item.question, SelectionQuestion)
                    and intersects(item.range, params.range)
                )
            )
        ]
        actions = []
        answered = [(id_, item) for id_, item in matching if item.answer is not None]
        for id_, item in answered:
            label = f": {item.question.text[:60]}" if len(answered) > 1 else ""
            actions.extend(
                [
                    server.action(f"Agent: Dismiss{label}", DISMISS, id_),
                    server.action(f"Agent: Continue discussion{label}", DISCUSS, id_),
                ]
            )
        if question is not None and not any(
            item.question == question for _, item in matching
        ):
            actions.append(
                server.action(
                    "Ask Agent", ASK, uri, question.comment_line, document.version
                )
            )
        logger.debug(
            "code actions returned count=%d matching_annotations=%d",
            len(actions),
            len(matching),
        )
        return actions

    @server.command(ASK)
    async def ask(uri: str, line: int, version: int):
        logger.debug("ask requested uri=%r line=%d version=%s", uri, line + 1, version)
        document = server.document(uri)
        if document is None or document.version != version:
            logger.debug("ask skipped: document missing or version changed")
            server.warn("the buffer changed; invoke Ask Agent again")
            return
        question = question_at(document.lines, line, context_limits)
        if question is None:
            logger.debug("ask skipped: no valid question at requested line")
            return
        target_line = question.target_line
        start = len(question.target) - len(question.target.lstrip())
        range_ = types.Range(
            start=document.position_to_client_units(types.Position(target_line, start)),
            end=document.position_to_client_units(
                types.Position(target_line, len(question.target))
            ),
        )
        await server.answer(uri, question, range_)

    @server.command(ASK_SELECTION)
    async def ask_selection(uri: str, selection: types.Range, text: str, snapshot: str):
        logger.debug("selection requested uri=%r", uri)
        document = server.document(uri)
        if document is None:
            server.warn("the buffer is no longer open")
            return
        if not 0 < len(text := text.strip()) <= MAX_QUESTION_CHARS:
            server.warn(f"enter a question of 1–{MAX_QUESTION_CHARS} characters")
            return
        if not snapshot.strip() or len(snapshot) > MAX_SELECTION_CHARS:
            server.warn(
                f"select nonblank code of at most {MAX_SELECTION_CHARS} characters"
            )
            return
        source = selection_text(document, selection)
        if source != snapshot:
            server.warn("the buffer changed; select the code again")
            return
        await server.answer(uri, SelectionQuestion(text, source), selection)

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
        logger.debug("follow-up requested annotation=%s", id_)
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
        logger.debug(
            "document changed uri=%r version=%s", uri, params.text_document.version
        )
        document = server.document(uri)
        if document is None:
            return
        lines = document.lines
        stale = []
        for id_, annotation in server.annotations.items():
            if annotation.uri != uri:
                continue
            question = annotation.question
            if isinstance(question, SelectionQuestion):
                unchanged = (
                    selection_text(document, annotation.range) == question.source
                )
            else:
                unchanged = (
                    question_at(lines, question.comment_line, context_limits)
                    == question
                )
            if not unchanged:
                stale.append(id_)
        for id_ in stale:
            server.remove(id_)
        if stale:
            logger.debug("annotations invalidated count=%d", len(stale))
            server.publish(uri)

    @server.feature(types.TEXT_DOCUMENT_DID_CLOSE)
    def did_close(params: types.DidCloseTextDocumentParams):
        uri = params.text_document.uri
        logger.debug("document closed uri=%r", uri)
        for id_ in [id_ for id_, item in server.annotations.items() if item.uri == uri]:
            server.remove(id_)
        server.publish(uri)

    @server.feature(types.SHUTDOWN)
    async def shutdown(*_):
        logger.info("LSP shutdown pending_jobs=%d", len(server.jobs))
        jobs = list(server.jobs)
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await server.agent.close()

    return server


def main():
    parser = argparse.ArgumentParser(
        prog="agentlsp",
        description="Serve agentlsp over stdio using a configured ACP subprocess.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {metadata.version('agentlsp')}",
    )
    parser.add_argument(
        "--agent-cwd", help="absolute session directory as seen by the agent"
    )
    parser.add_argument(
        "--agent-env",
        action="append",
        default=[],
        metavar="NAME",
        help="inherit an additional environment variable for the ACP launcher (repeatable)",
    )
    parser.add_argument(
        "--timeout", type=float, default=45, help="seconds per ACP turn (default: 45)"
    )
    parser.add_argument(
        "--log-level",
        choices=LEVELS,
        default="warning",
        help="application log level (default: warning)",
    )
    parser.add_argument(
        "--log-file", help="append application logs to this file instead of stderr"
    )
    parser.add_argument(
        "--max-reply-chars",
        type=int,
        default=DEFAULT_MAX_REPLY_CHARS,
        help=f"maximum characters per reply (default: {DEFAULT_MAX_REPLY_CHARS})",
    )
    parser.add_argument(
        "--context-lines",
        type=int,
        default=DEFAULT_CONTEXT_LIMITS.lines,
        help=f"context lines per side of a target (default: {DEFAULT_CONTEXT_LIMITS.lines})",
    )
    parser.add_argument(
        "--context-chars",
        type=int,
        default=DEFAULT_CONTEXT_LIMITS.chars,
        help=f"context characters per side of a target (default: {DEFAULT_CONTEXT_LIMITS.chars})",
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
    if any(not name or "=" in name or "\0" in name for name in args.agent_env):
        parser.error("--agent-env requires a nonempty variable name without '=' or NUL")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be positive and finite")
    if args.max_reply_chars <= 0:
        parser.error("--max-reply-chars must be positive")
    if args.context_lines < 0:
        parser.error("--context-lines must be nonnegative")
    if args.context_chars < 0:
        parser.error("--context-chars must be nonnegative")
    try:
        configure(args.log_level, args.log_file)
    except OSError as error:
        parser.error(f"cannot open log file: {error}")
    logger.info(
        "server starting version=%s pid=%d timeout=%s max_reply_chars=%d context_lines=%d context_chars=%d",
        metadata.version("agentlsp"),
        os.getpid(),
        args.timeout,
        args.max_reply_chars,
        args.context_lines,
        args.context_chars,
    )
    create_server(
        command,
        args.agent_cwd,
        args.timeout,
        agent_env=tuple(args.agent_env),
        max_reply_chars=args.max_reply_chars,
        context_limits=ContextLimits(args.context_lines, args.context_chars),
    ).start_io()
