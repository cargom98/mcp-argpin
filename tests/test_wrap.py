from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from mcp_argpin.cli import main
from mcp_argpin.paths import profile_path
from mcp_argpin.pins import set_pin
from mcp_argpin.wrap import unwrap_config, wrap_config


def _write_config(path: Path, servers: dict, extra: dict | None = None) -> None:
    payload = {"mcpServers": servers}
    if extra:
        payload.update(extra)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _stdio_server(python_cmd: str) -> dict:
    script = Path(__file__).resolve().parent / "mock_github_server.py"
    return {"command": python_cmd, "args": [str(script)]}


def test_wrap_and_unwrap_roundtrip(tmp_path, argpin_home, python_cmd):
    config = tmp_path / "mcp.json"
    original_obj = {
        "mcpServers": {
            "github": _stdio_server(python_cmd),
            "other": _stdio_server(python_cmd),
        },
        "keep": True,
    }
    original_text = json.dumps(original_obj, indent=2) + "\n"
    config.write_text(original_text, encoding="utf-8")
    set_pin(server="github", arg="owner", value="cargom98")
    set_pin(server="github", arg="repo", value="mcp-argpin")
    result = wrap_config(
        config_path=str(config),
        client=None,
        profile="default",
        only=set(),
        exclude=set(),
        dry_run=False,
    )
    wrapped = json.loads(config.read_text(encoding="utf-8"))
    assert wrapped["keep"] is True
    assert "other" in wrapped["mcpServers"]
    assert wrapped["mcpServers"]["github"] == {
        "command": "mcp-argpin",
        "args": ["serve", "--profile", "default", "--server", "github"],
    }
    profile = json.loads(profile_path("default").read_text(encoding="utf-8"))
    assert profile["wrapped_servers"]["github"]["args"] == original_obj["mcpServers"]["github"]["args"]
    if os.name != "nt":
        assert (profile_path("default").stat().st_mode & 0o777) == 0o600
        assert (config.stat().st_mode & 0o777) == 0o600
        assert (argpin_home.stat().st_mode & 0o777) == 0o700
    unwrap_config(config_path=str(config), client=None, profile="default")
    restored = config.read_text(encoding="utf-8")
    assert restored == original_text
    assert json.loads(restored) == original_obj
    assert result["backup_path"]
    assert Path(result["backup_path"]).is_file()


def test_wrap_dry_run_does_not_touch_disk(tmp_path, argpin_home, python_cmd):
    config = tmp_path / "mcp.json"
    _write_config(config, {"github": _stdio_server(python_cmd)})
    before = config.read_text(encoding="utf-8")
    set_pin(server="github", arg="owner", value="cargom98")
    result = wrap_config(
        config_path=str(config),
        client=None,
        profile="default",
        only=set(),
        exclude=set(),
        dry_run=True,
    )
    assert result["dry_run"] is True
    assert result["mcp_json"]["mcpServers"]["github"]["command"] == "mcp-argpin"
    assert result["mcp_json"]["mcpServers"]["github"]["args"][:1] == ["serve"]
    assert config.read_text(encoding="utf-8") == before
    assert not profile_path("default").exists()


def test_cli_wrap_unwrap_roundtrip(tmp_path, argpin_home, python_cmd):
    config = tmp_path / "mcp.json"
    original = {"mcpServers": {"github": _stdio_server(python_cmd)}, "keep": True}
    original_text = json.dumps(original, indent=2) + "\n"
    config.write_text(original_text, encoding="utf-8")
    set_pin(server="github", arg="owner", value="cargom98")
    assert main(["wrap", "--config", str(config), "--profile", "cli"]) == 0
    wrapped = json.loads(config.read_text(encoding="utf-8"))
    assert wrapped["mcpServers"]["github"]["command"] == "mcp-argpin"
    assert main(["unwrap", "--config", str(config), "--profile", "cli"]) == 0
    assert config.read_text(encoding="utf-8") == original_text


def _try_symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable: {exc}")


def test_wrap_refuses_symlinked_config(tmp_path, argpin_home, python_cmd):
    real = tmp_path / "real-mcp.json"
    link = tmp_path / "mcp.json"
    original = {"mcpServers": {"github": _stdio_server(python_cmd)}}
    real.write_text(json.dumps(original, indent=2) + "\n", encoding="utf-8")
    before = real.read_text(encoding="utf-8")
    set_pin(server="github", arg="owner", value="cargom98")
    _try_symlink(link, real)
    with pytest.raises(RuntimeError, match="symlinked config"):
        wrap_config(
            config_path=str(link),
            client=None,
            profile="default",
            only=set(),
            exclude=set(),
            dry_run=False,
        )
    assert real.read_text(encoding="utf-8") == before
