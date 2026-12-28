"""Connect to configured servers and list tool arguments. Never writes pins."""

from __future__ import annotations

import json
from typing import Any

from mcp_argpin.config import ServerSpec, is_argpin_entry, resolve_config
from mcp_argpin.log import get_logger
from mcp_argpin.pins import load_pins, pins_for_tool
from mcp_argpin.schema import argument_rows
from mcp_argpin.upstream import DEFAULT_TIMEOUT, UpstreamError, fetch_server_tools, tool_schema
from mcp_argpin.wrap import profile_original_servers

log = get_logger("mcp_argpin.inspect")


async def inspect_config(
    *,
    config_path: str | None,
    client: str | None,
    pins_path: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    only: set[str] | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    config = resolve_config(config_path, client)
    pins = load_pins(pins_path)
    servers = dict(config.servers)
    source = "config"
    wrapped = [name for name, spec in servers.items() if is_argpin_entry(name, spec)]
    if wrapped and profile:
        try:
            originals = profile_original_servers(profile)
        except FileNotFoundError:
            originals = {}
        if originals:
            servers = originals
            source = f"profile:{profile}"
    report_servers: list[dict[str, Any]] = []
    for name, spec in servers.items():
        if only and name not in only:
            continue
        report_servers.append(await _inspect_server(name, spec, pins, timeout=timeout))
    return {
        "config": str(config.path),
        "source": source,
        "pins_written": False,
        "servers": report_servers,
    }


async def _inspect_server(
    name: str,
    spec: ServerSpec,
    pins: dict[str, Any],
    *,
    timeout: float,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": name,
        "transport": spec.transport,
        "tools": [],
        "suggested": [],
        "error": None,
        "skipped": None,
    }
    if spec.is_http:
        entry["skipped"] = "remote HTTP is optional and not connected in this version"
        return entry
    if is_argpin_entry(name, spec):
        entry["skipped"] = "already wrapped by mcp-argpin; inspect the original config or pass --profile"
        return entry
    try:
        tools = await fetch_server_tools(spec, timeout=timeout)
    except (UpstreamError, Exception) as exc:
        entry["error"] = str(exc)
        log.error("inspect failed for %s: %s", name, exc)
        return entry
    suggested: set[str] = set()
    listed: list[dict[str, Any]] = []
    for tool in tools:
        tool_name = str(getattr(tool, "name", "") or "")
        schema = tool_schema(tool)
        rows = argument_rows(schema, pins_for_tool(pins, name, tool_name))
        for row in rows:
            if row["suggested"] and not row["pinned"]:
                suggested.add(row["name"])
        listed.append(
            {
                "name": tool_name,
                "description": getattr(tool, "description", None),
                "arguments": rows,
            }
        )
    entry["tools"] = listed
    entry["suggested"] = sorted(suggested)
    return entry


def format_inspect_report(report: dict[str, Any]) -> str:
    lines = [f"Config: {report['config']}", "Pins were not changed.", ""]
    for server in report.get("servers") or []:
        lines.append(f"{server['name']} ({server['transport']})")
        if server.get("skipped"):
            lines.append(f"  skipped: {server['skipped']}")
            lines.append("")
            continue
        if server.get("error"):
            lines.append(f"  error: {server['error']}")
            lines.append("")
            continue
        suggested = server.get("suggested") or []
        if suggested:
            lines.append("  suggested scope arguments: " + ", ".join(suggested))
        tools = server.get("tools") or []
        if not tools:
            lines.append("  (no tools)")
            lines.append("")
            continue
        for tool in tools:
            lines.append(f"  {tool['name']}")
            arguments = tool.get("arguments") or []
            if not arguments:
                lines.append("    (no arguments)")
                continue
            for arg in arguments:
                flags = []
                if arg.get("required"):
                    flags.append("required")
                if arg.get("suggested"):
                    flags.append("suggested")
                if arg.get("pinned"):
                    flags.append("pinned")
                type_text = arg.get("type") or "any"
                flag_text = f" [{', '.join(flags)}]" if flags else ""
                lines.append(f"    {arg['name']}: {type_text}{flag_text}")
        lines.append("")
    lines.append("inspect does not pin anything. Write pins with mcp-argpin pin, then wrap.")
    return "\n".join(lines) + "\n"


def dumps_report(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False) + "\n"
