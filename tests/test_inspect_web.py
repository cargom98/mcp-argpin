from __future__ import annotations

import json
import logging
import os
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from mcp_argpin.cli import main
from mcp_argpin.inspect import inspect_config
from mcp_argpin.pins import PinError, load_pins, set_pin
from mcp_argpin.schema import argument_rows


def _stdio_server(python_cmd: str) -> dict:
    script = Path(__file__).resolve().parent / "mock_github_server.py"
    return {"command": python_cmd, "args": [str(script)]}


def _write_config(path: Path, python_cmd: str) -> Path:
    path.write_text(
        json.dumps({"mcpServers": {"github": _stdio_server(python_cmd)}}, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def test_argument_rows_include_schema_value_suggestions():
    schema = {
        "type": "object",
        "properties": {
            "owner": {"type": "string"},
            "state": {"type": "string", "default": "open", "enum": ["open", "closed", "all"]},
            "limit": {"type": "integer", "examples": [10, 25]},
            "token": {"type": "string", "default": "ghp_not_a_real_secret_value"},
        },
        "required": ["owner"],
    }
    rows = {row["name"]: row for row in argument_rows(schema, {})}
    state_values = [item["value"] for item in rows["state"]["suggestions"]]
    assert "open" in state_values
    assert "closed" in state_values
    assert rows["state"]["suggested"] is False
    assert rows["owner"]["suggested"] is True
    assert rows["owner"]["suggestions"] == []
    limit_values = [item["value"] for item in rows["limit"]["suggestions"]]
    assert 10 in limit_values
    assert rows["token"]["suggestions"] == []


def test_inspect_web_page_lists_tools_and_does_not_preselect_suggestions(tmp_path, argpin_home, python_cmd):
    from mcp_argpin.inspect_web import build_page_model, render_inspect_page

    config = _write_config(tmp_path / "mcp.json", python_cmd)
    report = pytest.importorskip("asyncio").run(inspect_config(config_path=str(config), client=None, timeout=20))
    model = build_page_model(report, load_pins())
    html = render_inspect_page(model, token="test-token")
    assert "github" in html
    assert "create_issue" in html
    assert "owner" in html
    assert "suggested" in html
    assert "test-token" in html
    assert 'data-arg="owner"' in html
    assert 'data-suggested="true"' in html
    assert 'data-arg="owner"' in html and 'checked' not in html.split('data-arg="owner"', 1)[1][:400]
    assert not (argpin_home / "pins.json").exists()
    assert report["pins_written"] is False


def test_save_inspect_pins_requires_explicit_confirm(argpin_home):
    from mcp_argpin.inspect_web import save_inspect_pins

    with pytest.raises(PinError, match="confirm"):
        save_inspect_pins(
            {
                "pins": [{"server": "github", "tool": "*", "arg": "owner", "value": "cargom98"}],
            }
        )
    assert not (argpin_home / "pins.json").exists()


def test_save_inspect_pins_writes_user_only_file_and_refuses_secrets(argpin_home, caplog):
    from mcp_argpin.inspect_web import save_inspect_pins

    with caplog.at_level(logging.INFO, logger="mcp_argpin"):
        result = save_inspect_pins(
            {
                "confirm": True,
                "pins": [
                    {"server": "github", "tool": "*", "arg": "owner", "value": "cargom98"},
                    {"server": "github", "tool": "list_issues", "arg": "state", "value": "open"},
                ],
            }
        )
    data = load_pins()
    assert data["servers"]["github"]["*"]["owner"] == "cargom98"
    assert data["servers"]["github"]["list_issues"]["state"] == "open"
    pins_path = argpin_home / "pins.json"
    assert pins_path.is_file()
    if os.name != "nt":
        mode = stat.S_IMODE(pins_path.stat().st_mode)
        assert mode == 0o600
        dir_mode = stat.S_IMODE(argpin_home.stat().st_mode)
        assert dir_mode == 0o700
    assert result["saved"] == 2
    assert "cargom98" not in caplog.text
    assert "open" not in caplog.text or "saved" in caplog.text.lower()

    with pytest.raises(PinError, match="not secrets"):
        save_inspect_pins(
            {
                "confirm": True,
                "pins": [{"server": "github", "tool": "*", "arg": "api_key", "value": "abc"}],
            }
        )
    assert load_pins()["servers"]["github"]["*"]["owner"] == "cargom98"

    with pytest.raises(PinError, match="secret-looking"):
        save_inspect_pins(
            {
                "confirm": True,
                "pins": [{"server": "github", "tool": "*", "arg": "owner", "value": "ghp_thisisnotarealtoken"}],
            }
        )
    assert load_pins()["servers"]["github"]["*"]["owner"] == "cargom98"


def test_save_inspect_pins_is_all_or_nothing(argpin_home):
    from mcp_argpin.inspect_web import save_inspect_pins

    set_pin(server="github", arg="owner", value="cargom98")
    with pytest.raises(PinError):
        save_inspect_pins(
            {
                "confirm": True,
                "pins": [
                    {"server": "github", "tool": "*", "arg": "repo", "value": "mcp-argpin"},
                    {"server": "github", "tool": "*", "arg": "token", "value": "nope"},
                ],
            }
        )
    data = load_pins()
    assert data["servers"]["github"]["*"]["owner"] == "cargom98"
    assert "repo" not in data["servers"]["github"]["*"]


def test_inspect_web_bind_does_not_wait_for_reverse_dns(monkeypatch):
    from mcp_argpin.inspect_web import start_inspect_web

    def slow_getfqdn(host: str) -> str:
        time.sleep(2)
        return host

    monkeypatch.setattr(socket, "getfqdn", slow_getfqdn)
    started = time.time()
    server = start_inspect_web({"servers": []}, pins_path=None, host="127.0.0.1", port=0)
    try:
        assert time.time() - started < 1
        assert server.host == "127.0.0.1"
        assert server.port > 0
    finally:
        server.stop()


def test_inspect_web_http_save_and_token_guard(tmp_path, argpin_home, python_cmd):
    from mcp_argpin.inspect_web import start_inspect_web

    config = _write_config(tmp_path / "mcp.json", python_cmd)
    report = pytest.importorskip("asyncio").run(inspect_config(config_path=str(config), client=None, timeout=20))
    server = start_inspect_web(report, pins_path=None, host="127.0.0.1", port=0)
    try:
        assert server.host == "127.0.0.1"
        page = urllib.request.urlopen(server.url, timeout=5).read().decode("utf-8")
        assert "create_issue" in page
        assert "Save pins" in page or "Review" in page

        bare = f"http://127.0.0.1:{server.port}/"
        with pytest.raises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(bare, timeout=5)
        assert denied.value.code in {401, 403}

        payload = json.dumps(
            {
                "confirm": True,
                "pins": [{"server": "github", "tool": "*", "arg": "owner", "value": "cargom98"}],
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            server.save_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
        assert body["ok"] is True
        assert load_pins()["servers"]["github"]["*"]["owner"] == "cargom98"

        bad = urllib.request.Request(
            f"http://127.0.0.1:{server.port}/api/pins",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as post_denied:
            urllib.request.urlopen(bad, timeout=5)
        assert post_denied.value.code in {401, 403}
    finally:
        server.stop()
    assert (argpin_home / "pins.json").is_file()


def test_cli_inspect_web_serves_page_without_writing_pins(tmp_path, argpin_home, python_cmd):
    config = _write_config(tmp_path / "mcp.json", python_cmd)
    env = os.environ.copy()
    env["MCP_ARGPIN_HOME"] = str(argpin_home)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mcp_argpin",
            "inspect",
            "--config",
            str(config),
            "--web",
            "--no-open",
            "--port",
            "0",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    lines: list[str] = []

    def _read_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)

    reader = threading.Thread(target=_read_stdout, daemon=True)
    reader.start()
    try:
        url = ""
        deadline = time.time() + 20
        while time.time() < deadline:
            for line in list(lines):
                if "http://127.0.0.1:" in line:
                    url = line.strip().split()[-1]
                    break
            if url:
                break
            if proc.poll() is not None:
                reader.join(timeout=1)
                stderr = proc.stderr.read() if proc.stderr else ""
                raise AssertionError(
                    "inspect --web exited early: "
                    + stderr
                    + "\nstdout:\n"
                    + "".join(lines)
                )
            time.sleep(0.05)
        assert url.startswith("http://127.0.0.1:"), (
            "inspect --web did not print a localhost URL.\nstdout:\n" + "".join(lines)
        )
        html = urllib.request.urlopen(url, timeout=5).read().decode("utf-8")
        assert "create_issue" in html
        assert "owner" in html
        assert not (argpin_home / "pins.json").exists()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        reader.join(timeout=1)


def test_cli_inspect_without_web_keeps_text_output(tmp_path, argpin_home, python_cmd, capsys):
    config = _write_config(tmp_path / "mcp.json", python_cmd)
    code = main(["inspect", "--config", str(config)])
    captured = capsys.readouterr()
    assert code == 0
    assert "does not pin anything" in captured.out
    assert "http://127.0.0.1:" not in captured.out
    assert not (argpin_home / "pins.json").exists()
