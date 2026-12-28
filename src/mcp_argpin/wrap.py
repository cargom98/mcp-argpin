"""Wrap each selected stdio server behind mcp-argpin serve, and unwrap."""

from __future__ import annotations

import difflib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp_argpin.config import (
    McpConfig,
    ServerSpec,
    ensure_mapping,
    get_mapping,
    is_argpin_entry,
    load_config,
    parse_server,
    resolve_config,
)
from mcp_argpin.paths import (
    backups_dir,
    path_is_under,
    profile_path,
    refuse_symlink,
    write_config_file,
    write_private_file,
)
from mcp_argpin.pins import load_pins, resolve_pins_path, servers_with_pins

DEFAULT_PROFILE = "default"


def parse_name_list(value: str | None) -> set[str]:
    if not value:
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


def argpin_server_entry(profile: str, server: str, *, pins_path: str | None = None) -> dict[str, Any]:
    args = ["serve", "--profile", profile, "--server", server]
    if pins_path:
        args.extend(["--pins", pins_path])
    return {"command": "mcp-argpin", "args": args}


def _server_path(config: McpConfig, name: str) -> tuple[str, ...]:
    return config.server_paths.get(name) or config.servers_path


def select_servers(
    config: McpConfig,
    *,
    only: set[str],
    exclude: set[str],
    pinned_servers: set[str],
) -> tuple[list[str], list[str], dict[str, str]]:
    wrapped: list[str] = []
    kept: list[str] = []
    reasons: dict[str, str] = {}
    for name, spec in config.servers.items():
        if is_argpin_entry(name, spec):
            kept.append(name)
            reasons[name] = "already wrapped by mcp-argpin"
            continue
        if spec.is_http:
            kept.append(name)
            reasons[name] = "remote HTTP is optional and not wrapped in this version"
            continue
        if name in exclude:
            kept.append(name)
            reasons[name] = "excluded by --exclude"
            continue
        if only and name not in only:
            kept.append(name)
            reasons[name] = "not listed in --only"
            continue
        if not only and pinned_servers and name not in pinned_servers:
            kept.append(name)
            reasons[name] = "no pins configured for this server"
            continue
        wrapped.append(name)
    return wrapped, kept, reasons


def format_kept_reasons(kept: list[str], reasons: dict[str, str]) -> str:
    lines = []
    for name in kept:
        reason = reasons.get(name) or "left unwrapped"
        lines.append(f"  {name}: {reason}")
    if not lines:
        return ""
    return "Left unwrapped:\n" + "\n".join(lines)


def build_wrapped_config(
    config: McpConfig,
    wrapped_names: list[str],
    profile: str,
    *,
    pins_path: str | None = None,
) -> dict[str, Any]:
    new_data = json.loads(json.dumps(config.data))
    for name in wrapped_names:
        path = _server_path(config, name)
        servers = dict(get_mapping(new_data, path) or {})
        servers[name] = argpin_server_entry(profile, name, pins_path=pins_path)
        mapping = ensure_mapping(new_data, path)
        mapping.clear()
        mapping.update(servers)
    return new_data


def render_diff(before: str, after: str, path: Path) -> str:
    diff = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=str(path),
        tofile=str(path) + " (wrapped)",
    )
    return "".join(diff)


def save_profile(profile: str, payload: dict[str, Any]) -> Path:
    path = profile_path(profile)
    write_private_file(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return path


def load_profile(profile: str) -> dict[str, Any]:
    path = profile_path(profile)
    if not path.is_file():
        raise FileNotFoundError(f"Profile not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Profile {path} is not a JSON object")
    return data


def profile_original_servers(profile: str) -> dict[str, ServerSpec]:
    payload = load_profile(profile)
    wrapped = payload.get("wrapped_servers") or {}
    servers: dict[str, ServerSpec] = {}
    if isinstance(wrapped, dict):
        for name, raw in wrapped.items():
            if isinstance(raw, dict):
                servers[str(name)] = parse_server(str(name), raw)
    return servers


def backup_config(config: McpConfig, text: str | None = None) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    unique = uuid.uuid4().hex[:8]
    dest = backups_dir() / f"{stamp}-{unique}-{config.path.name}"
    payload = text if text is not None else config.original_text or config.path.read_text(encoding="utf-8")
    write_private_file(dest, payload)
    return dest


def confined_backup_path(raw: Any) -> Path | None:
    if not raw:
        return None
    candidate = Path(str(raw)).expanduser()
    if candidate.is_symlink() or not path_is_under(candidate, backups_dir()):
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_file() or resolved.is_symlink():
        return None
    if not path_is_under(resolved, backups_dir()):
        return None
    return resolved


def _require_config_path(path: Path) -> Path:
    refuse_symlink(path, what="config")
    return path


def wrap_config(
    *,
    config_path: str | None,
    client: str | None,
    profile: str,
    only: set[str],
    exclude: set[str],
    dry_run: bool,
    pins_path: str | None = None,
) -> dict[str, Any]:
    config = resolve_config(config_path, client)
    _require_config_path(config.path)
    pins = load_pins(pins_path)
    pinned = servers_with_pins(pins)
    wrapped, kept, reasons = select_servers(config, only=only, exclude=exclude, pinned_servers=pinned)
    if not wrapped:
        detail = format_kept_reasons(kept, reasons)
        raise RuntimeError(
            "No servers met the wrap criteria. Pin at least one argument, or pass --only."
            + (f"\n{detail}" if detail else "")
        )
    pins_flag = str(resolve_pins_path(pins_path)) if pins_path else None
    new_data = build_wrapped_config(config, wrapped, profile, pins_path=pins_flag)
    before = config.original_text or config.path.read_text(encoding="utf-8")
    after = json.dumps(new_data, indent=2, ensure_ascii=False) + "\n"
    result = {
        "config": str(config.path),
        "profile": profile,
        "wrapped": wrapped,
        "kept": kept,
        "kept_reasons": {name: reasons[name] for name in kept if name in reasons},
        "dry_run": dry_run,
        "diff": render_diff(before, after, config.path),
        "mcp_json": new_data,
    }
    if dry_run:
        return result
    wrapped_servers = {name: dict(config.servers[name].raw) for name in wrapped}
    existing: dict[str, Any] | None = None
    try:
        existing = load_profile(profile)
    except FileNotFoundError:
        existing = None
    if existing and isinstance(existing.get("wrapped_servers"), dict):
        merged = dict(existing["wrapped_servers"])
        merged.update(wrapped_servers)
        wrapped_servers = merged
        original_text = existing.get("original_text") or before
        original = existing.get("original") if isinstance(existing.get("original"), dict) else config.data
    else:
        original_text = before
        original = config.data
    backup = backup_config(config, original_text if existing is None else before)
    payload = {
        "name": profile,
        "config_path": str(config.path.resolve()),
        "servers_key": config.servers_key,
        "servers_path": list(config.servers_path),
        "client": config.client,
        "created_at": datetime.now(UTC).isoformat(),
        "backup_path": str(backup),
        "original": original,
        "original_text": original_text,
        "wrapped_servers": wrapped_servers,
        "kept_servers": kept,
        "pins_path": str(resolve_pins_path(pins_path)),
    }
    save_profile(profile, payload)
    write_config_file(config.path, after)
    result["backup_path"] = str(backup)
    result["profile_path"] = str(profile_path(profile))
    return result


def unwrap_config(
    *,
    config_path: str | None,
    client: str | None,
    profile: str,
) -> dict[str, Any]:
    payload = load_profile(profile)
    original_text = payload.get("original_text")
    original = payload.get("original")
    backup_file = confined_backup_path(payload.get("backup_path"))
    if not isinstance(original_text, str) or not original_text:
        if isinstance(original, dict):
            original_text = json.dumps(original, indent=2, ensure_ascii=False) + "\n"
        elif backup_file is not None:
            original_text = backup_file.read_text(encoding="utf-8")
            original = json.loads(original_text)
        else:
            raise RuntimeError("Profile is missing the original config and backup")
    elif not isinstance(original, dict):
        original = json.loads(original_text)
    target = Path(config_path).expanduser() if config_path else Path(payload["config_path"])
    if not target.is_file() and config_path is None:
        current = resolve_config(None, client)
        target = current.path
    _require_config_path(target)
    write_config_file(target, original_text)
    loaded = load_config(target)
    leftover = [name for name, spec in loaded.servers.items() if is_argpin_entry(name, spec)]
    if leftover:
        raise RuntimeError("Unwrap wrote the original config, but an mcp-argpin entry is still present")
    restored_path = tuple(payload.get("servers_path") or ()) or (payload.get("servers_key") or "mcpServers",)
    restored_map = get_mapping(original if isinstance(original, dict) else {}, restored_path) or {}
    return {
        "config": str(target),
        "profile": profile,
        "restored_servers": list(restored_map.keys()),
    }
