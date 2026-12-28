from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_argpin.cli import main
from mcp_argpin.inspect import inspect_config
from mcp_argpin.pins import load_pins


def _stdio_server(python_cmd: str) -> dict:
    script = Path(__file__).resolve().parent / "mock_github_server.py"
    return {"command": python_cmd, "args": [str(script)]}


@pytest.mark.asyncio
async def test_inspect_lists_arguments_and_suggests_scope_names(tmp_path, argpin_home, python_cmd):
    config = tmp_path / "mcp.json"
    config.write_text(
        json.dumps({"mcpServers": {"github": _stdio_server(python_cmd)}}, indent=2) + "\n",
        encoding="utf-8",
    )
    report = await inspect_config(config_path=str(config), client=None, timeout=20)
    assert report["pins_written"] is False
    server = report["servers"][0]
    assert server["name"] == "github"
    assert server["error"] is None
    names = {tool["name"] for tool in server["tools"]}
    assert "create_issue" in names
    create = next(tool for tool in server["tools"] if tool["name"] == "create_issue")
    args = {row["name"]: row for row in create["arguments"]}
    assert set(args) == {"owner", "repo", "title", "body"}
    assert args["owner"]["suggested"] is True
    assert args["repo"]["suggested"] is True
    assert args["title"]["suggested"] is False
    assert args["owner"]["pinned"] is False
    assert "owner" in server["suggested"]
    assert "repo" in server["suggested"]
    assert load_pins()["servers"] == {}
    assert not (argpin_home / "pins.json").exists()


def test_cli_inspect_does_not_write_pins(tmp_path, argpin_home, python_cmd, capsys):
    config = tmp_path / "mcp.json"
    config.write_text(
        json.dumps({"mcpServers": {"github": _stdio_server(python_cmd)}}, indent=2) + "\n",
        encoding="utf-8",
    )
    code = main(["inspect", "--config", str(config)])
    captured = capsys.readouterr()
    assert code == 0
    assert "create_issue" in captured.out
    assert "owner" in captured.out
    assert "suggested" in captured.out
    assert "does not pin anything" in captured.out
    assert not (argpin_home / "pins.json").exists()
