"""Load, validate, and write argument pin files. Pins are scope values, not secrets."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from mcp_argpin.paths import default_pins_path, refuse_symlink, write_private_file

ALL_TOOLS = "*"
_SECRET_NAME = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|authorization|credential|"
    r"private[_-]?key|access[_-]?key|bearer|client[_-]?secret)",
    re.IGNORECASE,
)
_SECRET_VALUE = re.compile(
    r"^(ghp_|gho_|ghu_|ghs_|ghr_|github_pat_|sk-|sk_live_|sk_test_|xox[baprs]-|Bearer\s)",
    re.IGNORECASE,
)


class PinError(ValueError):
    """A pin file or pin assignment is invalid."""


def looks_like_secret_name(name: str) -> bool:
    return bool(_SECRET_NAME.search(name.replace("-", "_")))


def looks_like_secret_value(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if _SECRET_VALUE.search(text):
        return True
    return False


def resolve_pins_path(path: str | Path | None) -> Path:
    if path:
        return Path(path).expanduser()
    return default_pins_path()


def empty_pins() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def load_pins(path: str | Path | None = None) -> dict[str, Any]:
    pins_path = resolve_pins_path(path)
    if not pins_path.is_file():
        return empty_pins()
    refuse_symlink(pins_path, what="pins")
    data = json.loads(pins_path.read_text(encoding="utf-8"))
    return validate_pins(data, source=str(pins_path))


def validate_pins(data: Any, *, source: str = "pins") -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PinError(f"{source} must contain a JSON object")
    servers = data.get("servers")
    if servers is None:
        servers = {}
    if not isinstance(servers, dict):
        raise PinError(f"{source} field 'servers' must be an object")
    cleaned_servers: dict[str, Any] = {}
    for server, tools in servers.items():
        server_name = str(server).strip()
        if not server_name:
            raise PinError(f"{source} has an empty server name")
        if not isinstance(tools, dict):
            raise PinError(f"{source} server {server_name!r} must be an object of tools")
        cleaned_tools: dict[str, dict[str, Any]] = {}
        for tool, args in tools.items():
            tool_name = str(tool).strip()
            if not tool_name:
                raise PinError(f"{source} server {server_name!r} has an empty tool name")
            if not isinstance(args, dict):
                raise PinError(f"{source} {server_name}.{tool_name} must be an object of argument pins")
            cleaned_args: dict[str, Any] = {}
            for arg, value in args.items():
                arg_name = str(arg).strip()
                _validate_pin_assignment(server_name, tool_name, arg_name, value)
                cleaned_args[arg_name] = value
            cleaned_tools[tool_name] = cleaned_args
        cleaned_servers[server_name] = cleaned_tools
    return {"version": 1, "servers": cleaned_servers}


def _validate_pin_assignment(server: str, tool: str, arg: str, value: Any) -> None:
    if not arg:
        raise PinError(f"Pin on {server}.{tool} has an empty argument name")
    if "." in arg or "/" in arg or "[" in arg:
        raise PinError(
            f"Pin {arg!r} on {server}.{tool} is nested. Version 0.1 pins top-level arguments only."
        )
    if looks_like_secret_name(arg):
        raise PinError(
            f"Refusing to store pin {arg!r} on {server}.{tool}. "
            "Pin files hold scope values such as owner or repo, not secrets."
        )
    if looks_like_secret_value(value):
        raise PinError(
            f"Refusing to store a secret-looking value for pin {arg!r} on {server}.{tool}. "
            "Use the OS keychain for secrets; secret injection is out of scope for this version."
        )
    if isinstance(value, (dict, list)):
        raise PinError(
            f"Pin {arg!r} on {server}.{tool} must be a string, number, boolean, or null. "
            "Nested pins are out of scope."
        )
    if value is not None and not isinstance(value, (str, int, float, bool)):
        raise PinError(f"Pin {arg!r} on {server}.{tool} has an unsupported value type")


def save_pins(data: dict[str, Any], path: str | Path | None = None) -> Path:
    pins_path = resolve_pins_path(path)
    validated = validate_pins(data, source=str(pins_path))
    write_private_file(pins_path, json.dumps(validated, indent=2, ensure_ascii=False) + "\n")
    return pins_path


def set_pin(
    *,
    server: str,
    arg: str,
    value: Any,
    tool: str | None = None,
    path: str | Path | None = None,
) -> dict[str, Any]:
    data = load_pins(path)
    tool_name = tool.strip() if tool else ALL_TOOLS
    _validate_pin_assignment(server, tool_name, arg, value)
    servers = data.setdefault("servers", {})
    tools = servers.setdefault(server, {})
    pins = dict(tools.get(tool_name) or {})
    pins[arg] = value
    tools[tool_name] = pins
    save_pins(data, path)
    return data


def unset_pin(
    *,
    server: str,
    arg: str,
    tool: str | None = None,
    path: str | Path | None = None,
) -> dict[str, Any]:
    data = load_pins(path)
    tool_name = tool.strip() if tool else ALL_TOOLS
    servers = data.get("servers") or {}
    tools = servers.get(server)
    if not isinstance(tools, dict) or tool_name not in tools:
        raise PinError(f"No pin named {arg!r} on {server}.{tool_name}")
    pins = dict(tools.get(tool_name) or {})
    if arg not in pins:
        raise PinError(f"No pin named {arg!r} on {server}.{tool_name}")
    pins.pop(arg)
    if pins:
        tools[tool_name] = pins
    else:
        tools.pop(tool_name, None)
    if not tools:
        servers.pop(server, None)
    save_pins(data, path)
    return data


def pins_for_tool(data: dict[str, Any], server: str, tool: str) -> dict[str, Any]:
    """Return merged pins for one tool. Tool-specific pins override server-wide pins."""

    servers = data.get("servers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return {}
    tools = servers.get(server)
    if not isinstance(tools, dict):
        return {}
    merged: dict[str, Any] = {}
    wildcard = tools.get(ALL_TOOLS)
    if isinstance(wildcard, dict):
        merged.update(wildcard)
    specific = tools.get(tool)
    if isinstance(specific, dict):
        merged.update(specific)
    return merged


def servers_with_pins(data: dict[str, Any]) -> set[str]:
    servers = data.get("servers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return set()
    named: set[str] = set()
    for server, tools in servers.items():
        if isinstance(tools, dict) and any(isinstance(args, dict) and args for args in tools.values()):
            named.add(str(server))
    return named
