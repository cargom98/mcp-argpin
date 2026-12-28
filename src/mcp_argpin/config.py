"""Load and interpret MCP client config files (mcp.json and friends)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp_argpin.paths import detect_config_path

SERVER_MAP_KEYS = ("mcpServers", "servers", "mcp_servers")
URL_KEYS = ("url", "serverUrl", "uri", "httpUrl")


@dataclass
class ServerSpec:
    name: str
    raw: dict[str, Any]
    transport: str
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None
    cwd: str | None = None
    url: str | None = None

    @property
    def is_http(self) -> bool:
        return self.transport in {"http", "sse", "streamable-http", "streamable_http"}


@dataclass
class McpConfig:
    path: Path
    data: dict[str, Any]
    servers_key: str
    servers: dict[str, ServerSpec]
    client: str | None = None
    servers_path: tuple[str, ...] = ("mcpServers",)
    server_paths: dict[str, tuple[str, ...]] = field(default_factory=dict)
    original_text: str = ""

    def dumps(self) -> str:
        return json.dumps(self.data, indent=2, ensure_ascii=False) + "\n"


def command_basename(command: str) -> str:
    text = str(command).replace("\\", "/").rstrip("/")
    return text.rsplit("/", 1)[-1]


def _as_str_dict(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items()}


def _first_url(raw: dict[str, Any]) -> Any:
    for key in URL_KEYS:
        value = raw.get(key)
        if value:
            return value
    return None


def _normalize_command(name: str, command: Any, args: Any) -> tuple[str, list[str]]:
    if args is None:
        args = []
    if not isinstance(args, list):
        raise ValueError(f"Server {name!r} args must be a list")
    arg_list = [str(item) for item in args]
    if isinstance(command, list):
        if not command:
            raise ValueError(f"Server {name!r} command list is empty")
        if not all(isinstance(part, str) and part.strip() for part in command):
            raise ValueError(f"Server {name!r} command list must contain non-empty strings")
        head, *rest = command
        return head, rest + arg_list
    if not isinstance(command, str) or not command.strip():
        raise ValueError(f"Server {name!r} command must be a string or a list of strings")
    return command, arg_list


def parse_server(name: str, raw: Any) -> ServerSpec:
    if not isinstance(raw, dict):
        raise ValueError(f"Server {name!r} must be an object")
    url = _first_url(raw)
    command = raw.get("command")
    transport = str(raw.get("type") or raw.get("transport") or "").lower()
    if url:
        if not transport:
            transport = "http"
        return ServerSpec(
            name=name,
            raw=dict(raw),
            transport=transport if transport else "http",
            url=str(url),
        )
    if command is None or command == "":
        raise ValueError(f"Server {name!r} needs a command or url")
    command_text, args = _normalize_command(name, command, raw.get("args") or [])
    env = raw.get("env")
    env_map = _as_str_dict(env) if isinstance(env, dict) else None
    cwd = raw.get("cwd")
    stored = dict(raw)
    stored["command"] = command_text
    stored["args"] = args
    return ServerSpec(
        name=name,
        raw=stored,
        transport="stdio",
        command=command_text,
        args=args,
        env=env_map,
        cwd=str(cwd) if cwd else None,
    )


def get_mapping(data: dict[str, Any], path: tuple[str, ...]) -> dict[str, Any] | None:
    current: Any = data
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current if isinstance(current, dict) else None


def ensure_mapping(data: dict[str, Any], path: tuple[str, ...]) -> dict[str, Any]:
    current: dict[str, Any] = data
    for key in path:
        nxt = current.get(key)
        if not isinstance(nxt, dict):
            nxt = {}
            current[key] = nxt
        current = nxt
    return current


def locate_server_maps(data: dict[str, Any]) -> list[tuple[tuple[str, ...], dict[str, Any]]]:
    """Return every server map in detection order, skipping empty maps when another map has servers."""

    found: list[tuple[tuple[str, ...], dict[str, Any]]] = []
    empty: list[tuple[tuple[str, ...], dict[str, Any]]] = []

    def _consider(path: tuple[str, ...], value: Any) -> None:
        if not isinstance(value, dict):
            return
        item = (path, value)
        if value:
            found.append(item)
        else:
            empty.append(item)

    for key in SERVER_MAP_KEYS:
        _consider((key,), data.get(key))
    mcp = data.get("mcp")
    if isinstance(mcp, dict):
        _consider(("mcp", "servers"), mcp.get("servers"))
    projects = data.get("projects")
    if isinstance(projects, dict):
        for project_path, project in projects.items():
            if isinstance(project, dict):
                _consider(("projects", str(project_path), "mcpServers"), project.get("mcpServers"))
    if found:
        return found
    if empty:
        return empty[:1]
    return [(("mcpServers",), {})]


def load_config(path: Path, client: str | None = None) -> McpConfig:
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    maps = locate_server_maps(data)
    servers: dict[str, ServerSpec] = {}
    server_paths: dict[str, tuple[str, ...]] = {}
    for map_path, raw_servers in maps:
        if not isinstance(raw_servers, dict):
            raise ValueError(f"{path} field {'.'.join(map_path)!r} must be an object")
        for name, raw in raw_servers.items():
            if name in servers:
                raise ValueError(f"Duplicate server name {name!r} in {path}")
            servers[name] = parse_server(name, raw)
            server_paths[name] = map_path
    primary = maps[0][0]
    return McpConfig(
        path=path,
        data=data,
        servers_key=primary[-1],
        servers=servers,
        client=client,
        servers_path=primary,
        server_paths=server_paths,
        original_text=text,
    )


def resolve_config(config: str | Path | None, client: str | None) -> McpConfig:
    if config:
        path = Path(config).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Config file not found: {path}")
        return load_config(path, client=client)
    detected_client, path = detect_config_path(client)
    return load_config(path, client=detected_client)


def is_argpin_entry(name: str, spec: ServerSpec) -> bool:
    args = spec.args
    command = spec.command or ""
    command_name = command_basename(command).lower()
    if command_name.endswith(".exe"):
        command_name = command_name[:-4]
    if command_name in {"mcp-argpin", "mcp_argpin"} and "serve" in args:
        return True
    if command_name in {"uvx", "uvx.exe"} and args[:1] == ["mcp-argpin"] and "serve" in args:
        return True
    if command_name in {"python", "python3", "py"} and "-m" in args and "mcp_argpin" in args and "serve" in args:
        return True
    source_command = spec.raw.get("command")
    source_args = spec.raw.get("args") if isinstance(spec.raw.get("args"), list) else []
    if isinstance(source_command, str):
        source_name = command_basename(source_command).lower()
        if source_name.endswith(".exe"):
            source_name = source_name[:-4]
        if source_name in {"uvx"} and source_args[:1] == ["mcp-argpin"] and "serve" in source_args:
            return True
        if source_name in {"mcp-argpin", "mcp_argpin"} and "serve" in source_args:
            return True
    return False
