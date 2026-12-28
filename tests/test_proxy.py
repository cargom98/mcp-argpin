from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from mcp_argpin.pins import set_pin
from mcp_argpin.wrap import wrap_config

PINNED_OWNER = "pinned-owner-VALUE"
PINNED_REPO = "pinned-repo-VALUE"
CALLER_OWNER = "caller-owner-VALUE"
CALLER_REPO = "caller-repo-VALUE"


def _stdio_server(python_cmd: str) -> dict:
    script = Path(__file__).resolve().parent / "mock_github_server.py"
    return {"command": python_cmd, "args": [str(script)]}


def _argpin_stdio(*args: str, extra_env: dict[str, str] | None = None) -> StdioServerParameters:
    env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    if extra_env:
        env.update(extra_env)
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_argpin", *args],
        env=env,
    )


def _result_text(result) -> str:
    content = getattr(result, "content", None) or []
    parts = []
    for block in content:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    if parts:
        return "\n".join(parts)
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return json.dumps(structured)
    return str(result)


def _schema(tool) -> dict:
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
    return dict(schema)


async def _wrap_github(tmp_path, python_cmd, profile: str = "e2e") -> Path:
    config = tmp_path / "mcp.json"
    config.write_text(
        json.dumps({"mcpServers": {"github": _stdio_server(python_cmd)}}, indent=2) + "\n",
        encoding="utf-8",
    )
    set_pin(server="github", arg="owner", value=PINNED_OWNER)
    set_pin(server="github", arg="repo", value=PINNED_REPO)
    wrap_config(
        config_path=str(config),
        client=None,
        profile=profile,
        only=set(),
        exclude=set(),
        dry_run=False,
    )
    return config


@pytest.mark.asyncio
async def test_pinned_arguments_disappear_from_listed_schema(tmp_path, argpin_home, python_cmd):
    await _wrap_github(tmp_path, python_cmd)
    params = _argpin_stdio(
        "serve",
        "--profile",
        "e2e",
        "--server",
        "github",
        extra_env={"MCP_ARGPIN_HOME": str(argpin_home)},
    )
    async with Client(params, read_timeout_seconds=30) as client:
        listed = await client.list_tools()
        create = next(tool for tool in listed.tools if tool.name == "create_issue")
        schema = _schema(create)
        properties = schema.get("properties") or {}
        required = schema.get("required") or []
        assert "owner" not in properties
        assert "repo" not in properties
        assert set(properties) == {"title", "body"}
        assert "owner" not in required
        assert "repo" not in required
        assert set(required) == {"title", "body"}


@pytest.mark.asyncio
async def test_caller_supplied_pinned_value_is_overwritten(tmp_path, argpin_home, python_cmd):
    await _wrap_github(tmp_path, python_cmd)
    params = _argpin_stdio(
        "serve",
        "--profile",
        "e2e",
        "--server",
        "github",
        extra_env={"MCP_ARGPIN_HOME": str(argpin_home)},
    )
    async with Client(params, read_timeout_seconds=30) as client:
        result = await client.call_tool(
            "create_issue",
            {
                "owner": CALLER_OWNER,
                "repo": CALLER_REPO,
                "title": "Bug",
                "body": "Details",
            },
        )
        payload = json.loads(_result_text(result))
        assert payload["owner"] == PINNED_OWNER
        assert payload["repo"] == PINNED_REPO
        assert payload["title"] == "Bug"
        assert payload["body"] == "Details"
        assert CALLER_OWNER not in _result_text(result)
        assert CALLER_REPO not in _result_text(result)


@pytest.mark.asyncio
async def test_undeclared_keys_are_rejected(tmp_path, argpin_home, python_cmd):
    await _wrap_github(tmp_path, python_cmd)
    params = _argpin_stdio(
        "serve",
        "--profile",
        "e2e",
        "--server",
        "github",
        extra_env={"MCP_ARGPIN_HOME": str(argpin_home)},
    )
    async with Client(params, read_timeout_seconds=30) as client:
        result = await client.call_tool(
            "create_issue",
            {"title": "Bug", "body": "Details", "token": "should-not-forward"},
        )
        assert result.is_error is True
        text = _result_text(result)
        assert "undeclared arguments" in text
        assert "token" in text
        assert "should-not-forward" not in text


@pytest.mark.asyncio
async def test_logs_do_not_contain_argument_values(tmp_path, argpin_home, python_cmd):
    import asyncio

    await _wrap_github(tmp_path, python_cmd, profile="logs")
    env = {
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "MCP_ARGPIN_HOME": str(argpin_home),
    }
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "mcp_argpin",
        "serve",
        "--profile",
        "logs",
        "--server",
        "github",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**dict(**{k: v for k, v in __import__("os").environ.items()}), **env},
    )
    assert proc.stdin is not None
    assert proc.stdout is not None
    assert proc.stderr is not None

    async def rpc(message: dict) -> dict:
        proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        await proc.stdin.drain()
        while True:
            line = await proc.stdout.readline()
            if not line:
                raise RuntimeError("proxy closed stdout")
            payload = json.loads(line.decode("utf-8"))
            if payload.get("id") == message.get("id"):
                return payload

    try:
        init = await rpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            }
        )
        assert "result" in init
        proc.stdin.write(
            (json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode("utf-8")
        )
        await proc.stdin.drain()
        called = await rpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "create_issue",
                    "arguments": {
                        "owner": CALLER_OWNER,
                        "repo": CALLER_REPO,
                        "title": "Bug",
                        "body": "Details",
                    },
                },
            }
        )
        assert "result" in called
    finally:
        proc.stdin.close()
        try:
            stderr = await asyncio.wait_for(proc.stderr.read(), timeout=5)
        except TimeoutError:
            proc.kill()
            stderr = await proc.stderr.read()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except TimeoutError:
            proc.kill()
            await proc.wait()
    log_text = stderr.decode("utf-8", errors="replace")
    assert "overwrote pinned argument owner on tool create_issue" in log_text
    assert "overwrote pinned argument repo on tool create_issue" in log_text
    for secret in (PINNED_OWNER, PINNED_REPO, CALLER_OWNER, CALLER_REPO, "Bug", "Details"):
        assert secret not in log_text
