"""Local inspect page for choosing and saving argument pins."""

from __future__ import annotations

import html
import json
import secrets
import socketserver
import threading
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from typing import Any
from urllib.parse import parse_qs, urlparse

from mcp_argpin.log import get_logger
from mcp_argpin.pins import (
    ALL_TOOLS,
    PinError,
    load_pins,
    looks_like_secret_name,
    pins_for_tool,
    resolve_pins_path,
    save_pins,
    validate_pins,
)

log = get_logger("mcp_argpin.inspect_web")

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class _LoopbackHTTPServer(ThreadingHTTPServer):
    """Bind localhost without a reverse-DNS lookup.

    HTTPServer.server_bind calls socket.getfqdn(), which can stall for tens of
    seconds on some macOS Python builds before the page URL is printed.
    """

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


def build_page_model(report: dict[str, Any], pins: dict[str, Any] | None = None) -> dict[str, Any]:
    pin_data = pins if isinstance(pins, dict) else load_pins()
    servers: list[dict[str, Any]] = []
    for server in report.get("servers") or []:
        name = str(server.get("name") or "")
        tools: list[dict[str, Any]] = []
        for tool in server.get("tools") or []:
            tool_name = str(tool.get("name") or "")
            current = pins_for_tool(pin_data, name, tool_name)
            arguments: list[dict[str, Any]] = []
            for arg in tool.get("arguments") or []:
                arg_name = str(arg.get("name") or "")
                pinned = arg_name in current
                arguments.append(
                    {
                        **arg,
                        "pinned": pinned,
                        "pinned_value": current.get(arg_name) if pinned else None,
                        "pin_scope": _pin_scope(pin_data, name, tool_name, arg_name) if pinned else ALL_TOOLS,
                        "secret_name": looks_like_secret_name(arg_name),
                    }
                )
            tools.append(
                {
                    "name": tool_name,
                    "description": tool.get("description"),
                    "arguments": arguments,
                }
            )
        servers.append(
            {
                "name": name,
                "transport": server.get("transport"),
                "tools": tools,
                "suggested": list(server.get("suggested") or []),
                "error": server.get("error"),
                "skipped": server.get("skipped"),
            }
        )
    return {
        "config": report.get("config"),
        "source": report.get("source"),
        "pins_written": False,
        "servers": servers,
        "pins": pin_data,
    }


def render_inspect_page(model: dict[str, Any], *, token: str) -> str:
    catalog = _render_catalog(model)
    payload = json.dumps(model, ensure_ascii=False).replace("<", "\\u003c")
    css = _read_asset("inspect.css")
    js = _read_asset("inspect.js")
    config = html.escape(str(model.get("config") or ""))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>mcp-argpin inspect</title>
  <style>{css}</style>
</head>
<body>
  <header class="top">
    <div>
      <p class="eyebrow">mcp-argpin</p>
      <h1>Choose argument pins</h1>
      <p class="lede">Browse servers and tools, use suggestions if they help,
      then confirm the values that belong to you. Nothing is saved until you confirm.</p>
      <p class="config">Config: <code>{config}</code></p>
    </div>
    <div class="top-actions">
      <label class="search">
        <span>Find a tool or argument</span>
        <input id="search" type="search" placeholder="owner, create_issue, repo…" autocomplete="off">
      </label>
      <label class="filter">
        <input id="suggested-only" type="checkbox">
        Suggested arguments only
      </label>
    </div>
  </header>
  <div class="layout">
    <nav class="servers" aria-label="Servers">
      {_render_server_nav(model)}
    </nav>
    <main id="catalog">
      {catalog}
    </main>
  </div>
  <footer class="savebar">
    <p id="selection-summary">No new pins selected.</p>
    <button type="button" id="review" disabled>Review and save pins</button>
  </footer>
  <dialog id="confirm">
    <form method="dialog" class="confirm-card">
      <h2>Confirm pins</h2>
      <p>These values will be written to your pin file. The model will not be able to choose them.</p>
      <ul id="confirm-list"></ul>
      <p id="confirm-error" class="error" hidden></p>
      <div class="confirm-actions">
        <button type="submit" value="cancel" class="secondary">Back</button>
        <button type="button" id="confirm-save">Save pins</button>
      </div>
    </form>
  </dialog>
  <div id="toast" class="toast" hidden></div>
  <script type="application/json" id="inspect-data">{payload}</script>
  <script>window.ARGPIN_TOKEN = {json.dumps(token)};</script>
  <script>{js}</script>
</body>
</html>
"""


def save_inspect_pins(payload: dict[str, Any], path: str | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PinError("Save request must be a JSON object")
    if payload.get("confirm") is not True:
        raise PinError("Refusing to save pins until you confirm the selected values")
    pins = payload.get("pins") or []
    unpins = payload.get("unpins") or []
    if not isinstance(pins, list) or not isinstance(unpins, list):
        raise PinError("pins and unpins must be lists")
    if not pins and not unpins:
        raise PinError("Select at least one pin to save")

    data = load_pins(path)
    servers = data.setdefault("servers", {})
    for item in unpins:
        server, tool, arg = _assignment_keys(item)
        tools = servers.get(server)
        if not isinstance(tools, dict) or tool not in tools:
            raise PinError(f"No pin named {arg!r} on {server}.{tool}")
        current = dict(tools.get(tool) or {})
        if arg not in current:
            raise PinError(f"No pin named {arg!r} on {server}.{tool}")
        current.pop(arg)
        if current:
            tools[tool] = current
        else:
            tools.pop(tool, None)
        if not tools:
            servers.pop(server, None)

    for item in pins:
        server, tool, arg = _assignment_keys(item)
        if "value" not in item:
            raise PinError(f"Pin {arg!r} on {server}.{tool} needs a value")
        value = _coerce_value(item.get("value"), item.get("type"))
        tools = servers.setdefault(server, {})
        current = dict(tools.get(tool) or {})
        current[arg] = value
        tools[tool] = current

    validated = validate_pins(data, source="inspect page")
    save_pins(validated, path)
    saved = len(pins)
    removed = len(unpins)
    log.info("saved %s pin(s) and removed %s pin(s) from the inspect page", saved, removed)
    return {
        "ok": True,
        "saved": saved,
        "removed": removed,
        "path": str(resolve_pins_path(path)),
        "pins": validated,
    }


@dataclass
class InspectWebServer:
    host: str
    port: int
    token: str
    httpd: ThreadingHTTPServer
    thread: threading.Thread

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/?token={self.token}"

    @property
    def save_url(self) -> str:
        return f"http://{self.host}:{self.port}/api/pins?token={self.token}"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def start_inspect_web(
    report: dict[str, Any],
    *,
    pins_path: str | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
) -> InspectWebServer:
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("inspect --web listens on localhost only")
    token = secrets.token_urlsafe(24)
    state = _InspectState(report=report, pins_path=pins_path, token=token)
    handler = _make_handler(state)
    httpd = _LoopbackHTTPServer((host, port), handler)
    bound_host, bound_port = httpd.server_address[:2]
    thread = threading.Thread(target=httpd.serve_forever, name="mcp-argpin-inspect-web", daemon=True)
    thread.start()
    return InspectWebServer(
        host=str(bound_host),
        port=int(bound_port),
        token=token,
        httpd=httpd,
        thread=thread,
    )


def run_inspect_web(
    report: dict[str, Any],
    *,
    pins_path: str | None = None,
    port: int = 0,
    open_browser: bool = True,
) -> int:
    server = start_inspect_web(report, pins_path=pins_path, port=port)
    print("Inspect page ready. Pins are saved only after you confirm them.", flush=True)
    print(server.url, flush=True)
    print("Press Ctrl+C to stop the page.", flush=True)
    if open_browser:
        webbrowser.open(server.url)
    try:
        while server.thread.is_alive():
            server.thread.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\nStopped the inspect page. Pins were not changed unless you saved them.", flush=True)
    finally:
        server.stop()
    return 0


class _InspectState:
    def __init__(self, *, report: dict[str, Any], pins_path: str | None, token: str) -> None:
        self.report = report
        self.pins_path = pins_path
        self.token = token
        self.lock = threading.Lock()

    def model(self) -> dict[str, Any]:
        return build_page_model(self.report, load_pins(self.pins_path))


def _make_handler(state: _InspectState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            log.debug("inspect page %s", format % args)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/favicon.ico":
                _send(self, 204, b"", "image/x-icon")
                return
            if not _authorized(self, state.token):
                _send(self, 403, b"Forbidden", "text/plain; charset=utf-8")
                return
            if parsed.path in {"/", "/index.html"}:
                page = render_inspect_page(state.model(), token=state.token)
                _send(self, 200, page.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/state":
                body = json.dumps(state.model(), ensure_ascii=False).encode("utf-8")
                _send(self, 200, body, "application/json; charset=utf-8")
                return
            _send(self, 404, b"Not found", "text/plain; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802
            if not _authorized(self, state.token):
                _send(self, 403, b'{"ok": false, "error": "Forbidden"}', "application/json; charset=utf-8")
                return
            parsed = urlparse(self.path)
            if parsed.path != "/api/pins":
                _send(self, 404, b'{"ok": false, "error": "Not found"}', "application/json; charset=utf-8")
                return
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
                with state.lock:
                    result = save_inspect_pins(payload, state.pins_path)
            except (PinError, json.JSONDecodeError, ValueError) as exc:
                body = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                _send(self, 400, body, "application/json; charset=utf-8")
                return
            body = json.dumps(result, ensure_ascii=False).encode("utf-8")
            _send(self, 200, body, "application/json; charset=utf-8")

    return Handler


def _authorized(handler: BaseHTTPRequestHandler, token: str) -> bool:
    host = (handler.headers.get("Host") or "").split(":")[0].strip().lower()
    if host and host not in LOOPBACK_HOSTS:
        return False
    parsed = urlparse(handler.path)
    query = parse_qs(parsed.query)
    given = (query.get("token") or [""])[0] or (handler.headers.get("X-Argpin-Token") or "")
    if len(given) != len(token):
        return False
    return secrets.compare_digest(given, token)


def _send(handler: BaseHTTPRequestHandler, status: int, body: bytes, content_type: str) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.end_headers()
    handler.wfile.write(body)


def _render_server_nav(model: dict[str, Any]) -> str:
    items: list[str] = []
    for index, server in enumerate(model.get("servers") or []):
        name = html.escape(str(server.get("name") or ""))
        suggested = server.get("suggested") or []
        badge = f'<span class="count">{len(suggested)} suggested</span>' if suggested else ""
        status = ""
        if server.get("skipped"):
            status = '<span class="status">skipped</span>'
        elif server.get("error"):
            status = '<span class="status error">error</span>'
        current = " current" if index == 0 else ""
        items.append(
            f'<button type="button" class="server-link{current}" data-server="{name}">{name}{badge}{status}</button>'
        )
    return "\n".join(items) or "<p>No servers found.</p>"


def _render_catalog(model: dict[str, Any]) -> str:
    sections: list[str] = []
    for index, server in enumerate(model.get("servers") or []):
        name = html.escape(str(server.get("name") or ""))
        hidden = "" if index == 0 else " hidden"
        parts = [f'<section class="server-panel{hidden}" data-server-panel="{name}">', f"<h2>{name}</h2>"]
        if server.get("skipped"):
            parts.append(f'<p class="note">Skipped: {html.escape(str(server["skipped"]))}</p></section>')
            sections.append("".join(parts))
            continue
        if server.get("error"):
            parts.append(f'<p class="note error">Error: {html.escape(str(server["error"]))}</p></section>')
            sections.append("".join(parts))
            continue
        suggested = server.get("suggested") or []
        if suggested:
            chips = "".join(
                (
                    f'<button type="button" class="chip jump" data-jump="{html.escape(str(item))}">'
                    f"{html.escape(str(item))}</button>"
                )
                for item in suggested
            )
            parts.append(
                '<div class="suggest-bar"><p>Suggested scope arguments. These are hints only.</p>'
                f'<div class="chips">{chips}</div></div>'
            )
        tools = server.get("tools") or []
        if not tools:
            parts.append("<p class=\"note\">No tools listed.</p>")
        for tool in tools:
            parts.append(_render_tool(name, tool))
        parts.append("</section>")
        sections.append("".join(parts))
    return "\n".join(sections) or "<p>No servers found.</p>"


def _render_tool(server_name: str, tool: dict[str, Any]) -> str:
    tool_name = html.escape(str(tool.get("name") or ""))
    description = tool.get("description")
    desc_html = f'<p class="tool-desc">{html.escape(str(description))}</p>' if description else ""
    rows = [_render_argument(server_name, tool_name, arg) for arg in tool.get("arguments") or []]
    body = "".join(rows) or '<p class="note">No arguments.</p>'
    return (
        f'<article class="tool" data-tool="{tool_name}" data-server="{server_name}">'
        f"<header><h3>{tool_name}</h3>{desc_html}</header>{body}</article>"
    )


def _render_argument(server_name: str, tool_name: str, arg: dict[str, Any]) -> str:
    arg_name = html.escape(str(arg.get("name") or ""))
    suggested = "true" if arg.get("suggested") else "false"
    pinned = bool(arg.get("pinned"))
    secret = bool(arg.get("secret_name"))
    type_text = html.escape(str(arg.get("type") or "any"))
    flags: list[str] = []
    if arg.get("required"):
        flags.append('<span class="flag">required</span>')
    if arg.get("suggested"):
        flags.append('<span class="flag suggested">suggested</span>')
    if pinned:
        flags.append('<span class="flag pinned">pinned</span>')
    description = arg.get("description")
    desc_html = f'<p class="arg-desc">{html.escape(str(description))}</p>' if description else ""
    value = "" if arg.get("pinned_value") is None else html.escape(_display_value(arg.get("pinned_value")), quote=True)
    checked = " checked" if pinned else ""
    disabled = " disabled" if secret else ""
    secret_note = '<p class="note error">Secret-looking names cannot be pinned.</p>' if secret else ""
    suggestions = []
    for item in arg.get("suggestions") or []:
        raw = item.get("value")
        label = html.escape(_display_value(raw))
        source = html.escape(str(item.get("source") or "schema"))
        encoded = html.escape(json.dumps(raw, ensure_ascii=False), quote=True)
        suggestions.append(
            f'<button type="button" class="chip suggestion" data-value="{encoded}">'
            f"{label}<small>{source}</small></button>"
        )
    suggestion_html = f'<div class="chips">{"".join(suggestions)}</div>' if suggestions else ""
    scope = arg.get("pin_scope") or ALL_TOOLS
    every_selected = " selected" if scope == ALL_TOOLS else ""
    tool_selected = " selected" if scope != ALL_TOOLS else ""
    return f"""
      <div class="arg" data-arg="{arg_name}" data-suggested="{suggested}"
           data-server="{server_name}" data-tool="{tool_name}" data-type="{type_text}"
           data-pinned="{str(pinned).lower()}">
        <label class="pin-choice">
          <input type="checkbox" class="pin-toggle"{checked}{disabled}>
          <span class="arg-name">{arg_name}</span>
          <span class="arg-type">{type_text}</span>
          {"".join(flags)}
        </label>
        {desc_html}
        {secret_note}
        <div class="pin-fields">
          <label>Value
            <input type="text" class="pin-value" value="{value}" placeholder="Value to pin"{disabled}>
          </label>
          <label>Apply to
            <select class="pin-scope"{disabled}>
              <option value="{ALL_TOOLS}"{every_selected}>Every tool on this server</option>
              <option value="{tool_name}"{tool_selected}>This tool only</option>
            </select>
          </label>
        </div>
        {suggestion_html}
      </div>
    """


def _display_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _pin_scope(pins: dict[str, Any], server: str, tool: str, arg: str) -> str:
    servers = pins.get("servers") if isinstance(pins, dict) else None
    tools = servers.get(server) if isinstance(servers, dict) else None
    if not isinstance(tools, dict):
        return ALL_TOOLS
    specific = tools.get(tool)
    if isinstance(specific, dict) and arg in specific:
        return tool
    return ALL_TOOLS


def _assignment_keys(item: Any) -> tuple[str, str, str]:
    if not isinstance(item, dict):
        raise PinError("Each pin must be an object")
    server = str(item.get("server") or "").strip()
    arg = str(item.get("arg") or "").strip()
    tool = str(item.get("tool") or ALL_TOOLS).strip() or ALL_TOOLS
    if not server or not arg:
        raise PinError("Each pin needs a server and argument name")
    return server, tool, arg


def _coerce_value(value: Any, type_name: Any) -> Any:
    kind = str(type_name or "").lower()
    if kind == "integer":
        if isinstance(value, bool) or value is None:
            raise PinError("Integer pins need a whole number")
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
        raise PinError("Integer pins need a whole number")
    if kind == "number":
        if isinstance(value, bool) or value is None:
            raise PinError("Number pins need a numeric value")
        if isinstance(value, (int, float)):
            return value
        try:
            return float(str(value).strip())
        except ValueError as exc:
            raise PinError("Number pins need a numeric value") from exc
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"true", "1", "yes"}:
            return True
        if text in {"false", "0", "no"}:
            return False
        raise PinError("Boolean pins need true or false")
    if kind == "null":
        return None
    if isinstance(value, (dict, list)):
        raise PinError("Nested pins are out of scope")
    return value


def _read_asset(name: str) -> str:
    return files("mcp_argpin").joinpath("web", name).read_text(encoding="utf-8")
