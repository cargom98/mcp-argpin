"""Connect to local stdio MCP servers and list their tools."""

from __future__ import annotations

import asyncio
import shutil
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp import Client, StdioServerParameters

from mcp_argpin.config import ServerSpec
from mcp_argpin.log import get_logger

log = get_logger("mcp_argpin.upstream")

DEFAULT_TIMEOUT = 25.0
MAX_LIST_PAGES = 50
MAX_TOOLS = 500


class UpstreamError(Exception):
    """A single upstream server failed to start or list tools."""


def resolve_stdio_command(command: str) -> str:
    if sys.platform != "win32":
        return command
    found = shutil.which(command)
    return found or command


def stdio_params(spec: ServerSpec) -> StdioServerParameters:
    if spec.transport != "stdio" or not spec.command:
        raise UpstreamError(f"{spec.name}: local stdio servers are required in this version")
    return StdioServerParameters(
        command=resolve_stdio_command(spec.command),
        args=spec.args,
        env=spec.env or None,
        cwd=spec.cwd,
    )


@asynccontextmanager
async def connect_stdio(spec: ServerSpec, *, timeout: float = DEFAULT_TIMEOUT) -> AsyncIterator[Client]:
    params = stdio_params(spec)
    client = Client(params, read_timeout_seconds=timeout)
    try:
        async with client:
            yield client
    except UpstreamError:
        raise
    except Exception as exc:
        raise UpstreamError(f"{spec.name}: {exc}") from exc


async def list_all_tools(client: Client) -> list[Any]:
    tools: list[Any] = []
    cursor: str | None = None
    seen: set[str] = set()
    for _ in range(MAX_LIST_PAGES):
        result = await client.list_tools(cursor=cursor)
        tools.extend(list(getattr(result, "tools", None) or []))
        if len(tools) >= MAX_TOOLS:
            log.warning("truncated upstream catalog at %s tools", MAX_TOOLS)
            return tools[:MAX_TOOLS]
        next_cursor = getattr(result, "next_cursor", None)
        if not next_cursor:
            return tools
        cursor_text = str(next_cursor)
        if cursor_text in seen:
            log.warning("stopped listing tools after a repeated pagination cursor")
            return tools
        seen.add(cursor_text)
        cursor = cursor_text
    log.warning("stopped listing tools after %s pages", MAX_LIST_PAGES)
    return tools


async def fetch_server_tools(spec: ServerSpec, *, timeout: float = DEFAULT_TIMEOUT) -> list[Any]:
    async with connect_stdio(spec, timeout=timeout) as client:
        return await asyncio.wait_for(list_all_tools(client), timeout=timeout)


def tool_schema(tool: Any) -> dict[str, Any]:
    schema = getattr(tool, "input_schema", None)
    if schema is None:
        schema = getattr(tool, "inputSchema", None)
    return dict(schema) if isinstance(schema, dict) else {"type": "object", "properties": {}}
