"""Stdio proxy that hides pinned arguments and inserts the pinned values on call."""

from __future__ import annotations

from typing import Any

import mcp_types as types
from mcp.server.lowlevel.server import Server
from mcp.server.stdio import stdio_server

from mcp_argpin import __version__
from mcp_argpin.config import ServerSpec, parse_server
from mcp_argpin.log import get_logger
from mcp_argpin.pins import load_pins, pins_for_tool
from mcp_argpin.schema import ArgumentError, apply_pins, strip_pinned_arguments
from mcp_argpin.upstream import connect_stdio, list_all_tools, tool_schema
from mcp_argpin.wrap import load_profile

log = get_logger("mcp_argpin.proxy")


class ProxyRuntime:
    def __init__(self, spec: ServerSpec, pins: dict[str, Any], server_name: str) -> None:
        self.spec = spec
        self.pins = pins
        self.server_name = server_name
        self.client: Any = None
        self.schemas: dict[str, dict[str, Any]] = {}

    async def refresh_tools(self) -> list[Any]:
        if self.client is None:
            raise RuntimeError("upstream client is not connected")
        tools = await list_all_tools(self.client)
        self.schemas = {str(tool.name): tool_schema(tool) for tool in tools}
        return tools

    def pins_for(self, tool: str) -> dict[str, Any]:
        return pins_for_tool(self.pins, self.server_name, tool)

    async def list_tools(self) -> types.ListToolsResult:
        tools = await self.refresh_tools()
        rewritten = []
        for tool in tools:
            schema = tool_schema(tool)
            pinned = self.pins_for(str(tool.name))
            rewritten.append(tool.model_copy(update={"input_schema": strip_pinned_arguments(schema, pinned)}))
        return types.ListToolsResult(tools=rewritten)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None) -> types.CallToolResult:
        if self.client is None:
            raise RuntimeError("upstream client is not connected")
        if name not in self.schemas:
            await self.refresh_tools()
        schema = self.schemas.get(name)
        if schema is None:
            return _error_result(f"unknown tool {name!r}")
        try:
            forwarded = apply_pins(
                tool=name,
                schema=schema,
                arguments=arguments,
                pins=self.pins_for(name),
            )
        except ArgumentError as exc:
            log.info("rejected tools/call for %s: %s", name, exc)
            return _error_result(str(exc))
        result = await self.client.call_tool(name, forwarded)
        if isinstance(result, types.CallToolResult):
            return result
        return types.CallToolResult(
            content=list(getattr(result, "content", None) or []),
            structured_content=getattr(result, "structured_content", None),
            is_error=bool(getattr(result, "is_error", False)),
        )


def _error_result(message: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=message)],
        is_error=True,
    )


def spec_from_profile(profile: str, server: str) -> ServerSpec:
    payload = load_profile(profile)
    wrapped = payload.get("wrapped_servers") or {}
    if not isinstance(wrapped, dict) or server not in wrapped:
        raise RuntimeError(f"Profile {profile!r} has no wrapped server {server!r}")
    raw = wrapped[server]
    if not isinstance(raw, dict):
        raise RuntimeError(f"Profile {profile!r} server {server!r} is not an object")
    spec = parse_server(server, raw)
    if spec.is_http:
        raise RuntimeError(f"Server {server!r} is remote HTTP, which this version does not proxy")
    return spec


def build_server(runtime: ProxyRuntime, capabilities: Any | None = None) -> Server:
    async def on_list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
        return await runtime.list_tools()

    async def on_call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        arguments = params.arguments
        if arguments is not None and not isinstance(arguments, dict):
            return _error_result("arguments must be a JSON object")
        return await runtime.call_tool(params.name, arguments)

    handlers: dict[str, Any] = {
        "on_list_tools": on_list_tools,
        "on_call_tool": on_call_tool,
    }
    resources = getattr(capabilities, "resources", None) if capabilities is not None else None
    prompts = getattr(capabilities, "prompts", None) if capabilities is not None else None
    if resources is not None:

        async def on_list_resources(_ctx: Any, params: Any) -> types.ListResourcesResult:
            cursor = getattr(params, "cursor", None) if params is not None else None
            return await runtime.client.list_resources(cursor=cursor)

        async def on_read_resource(
            _ctx: Any, params: types.ReadResourceRequestParams
        ) -> types.ReadResourceResult:
            return await runtime.client.read_resource(params.uri)

        handlers["on_list_resources"] = on_list_resources
        handlers["on_read_resource"] = on_read_resource
    if prompts is not None:

        async def on_list_prompts(_ctx: Any, params: Any) -> types.ListPromptsResult:
            cursor = getattr(params, "cursor", None) if params is not None else None
            return await runtime.client.list_prompts(cursor=cursor)

        async def on_get_prompt(_ctx: Any, params: types.GetPromptRequestParams) -> types.GetPromptResult:
            arguments = params.arguments if isinstance(params.arguments, dict) else None
            return await runtime.client.get_prompt(params.name, arguments)

        handlers["on_list_prompts"] = on_list_prompts
        handlers["on_get_prompt"] = on_get_prompt

    return Server(
        f"mcp-argpin:{runtime.server_name}",
        version=__version__,
        instructions=(
            f"Pinned arguments for {runtime.server_name} are supplied by mcp-argpin. "
            "Do not ask the user for those values."
        ),
        **handlers,
    )


async def run_stdio(runtime: ProxyRuntime) -> None:
    async with connect_stdio(runtime.spec, timeout=60.0) as client:
        runtime.client = client
        await runtime.refresh_tools()
        capabilities = getattr(client, "server_capabilities", None)
        server = build_server(runtime, capabilities)
        try:
            async with stdio_server() as (read_stream, write_stream):
                await server.run(read_stream, write_stream, server.create_initialization_options())
        finally:
            runtime.client = None


async def serve_profile(profile: str, server: str, pins_path: str | None = None) -> None:
    spec = spec_from_profile(profile, server)
    payload = load_profile(profile)
    pins = load_pins(pins_path or payload.get("pins_path"))
    runtime = ProxyRuntime(spec, pins, server)
    await run_stdio(runtime)
