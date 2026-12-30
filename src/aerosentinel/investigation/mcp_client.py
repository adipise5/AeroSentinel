import asyncio
import sys
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path

from anyio.from_thread import start_blocking_portal
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from aerosentinel.investigation import InvestigationError
from aerosentinel.investigation.contracts import RULE_CAUSE, TOOL_RULES, ToolEvidence


@asynccontextmanager
async def open_session(parameters):
    async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
        async with asyncio.timeout(7):
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            if tools != TOOL_RULES.keys():
                raise InvestigationError("MCP tool inventory differs from the local allowlist.")
        yield session


async def call_tool(session, name, incident):
    async with asyncio.timeout(4):
        result = await session.call_tool(name, {"incident_id": incident})
    if result.isError or not result.structuredContent:
        raise InvestigationError("MCP tool did not return valid structured evidence.")
    return ToolEvidence.model_validate(result.structuredContent)


class Broker:
    def __init__(
        self,
        stack: ExitStack,
        database: Path,
        incident: str,
        *,
        metadata: Path | None = None,
        history: Path | None = None,
        max_calls: int = 8,
    ):
        self.incident = incident
        self.max_calls = max_calls
        self.calls = 0
        self.rejected = 0
        self.facts = {}
        self.cache = {}
        self.context = None
        self.portal = stack.enter_context(start_blocking_portal())
        args = [
            "-m",
            "aerosentinel.investigation.evidence_server",
            str(database.resolve()),
            incident,
        ]
        for flag, path in (("--metadata", metadata), ("--history", history)):
            if path:
                args.extend((flag, str(path.resolve())))
        self.session = stack.enter_context(
            self.portal.wrap_async_context_manager(
                open_session(StdioServerParameters(command=sys.executable, args=args))
            )
        )

    def fetch(self, name: str, arguments: dict, allowed: set[str]) -> ToolEvidence:
        if (
            name not in TOOL_RULES
            or name not in allowed
            or arguments != {"incident_id": self.incident}
        ):
            self.rejected += 1
            raise InvestigationError("Rejected an out-of-scope MCP tool request.")
        if name in self.cache:
            return self.cache[name]
        for attempt in range(2):
            if self.calls >= self.max_calls:
                raise InvestigationError("MCP tool-call limit was reached.")
            self.calls += 1
            try:
                evidence = self.portal.call(call_tool, self.session, name, self.incident)
                break
            except TimeoutError:
                if attempt:
                    raise
        context = evidence.context
        if context.incident_id != self.incident or (
            self.context is not None and self.context != context
        ):
            raise InvestigationError("MCP evidence identity does not match this investigation.")
        for fact in evidence.facts:
            if fact.ref.startswith("e") and (
                RULE_CAUSE.get(fact.rule) != fact.cause
                or (fact.primary and fact.rule != context.primary_rule)
            ):
                raise InvestigationError("MCP fact does not match the incident rules.")
            if self.facts.setdefault(fact.ref, fact) != fact:
                raise InvestigationError("Inconsistent MCP fact identity.")
        self.context = context
        self.cache[name] = evidence
        return evidence
