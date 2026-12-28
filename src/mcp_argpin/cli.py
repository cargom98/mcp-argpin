"""mcp-argpin command-line interface."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from typing import Any

from mcp_argpin import __version__
from mcp_argpin.inspect import dumps_report, format_inspect_report, inspect_config
from mcp_argpin.log import configure_logging
from mcp_argpin.paths import CLIENTS, default_pins_path
from mcp_argpin.pins import PinError, load_pins, resolve_pins_path, set_pin, unset_pin
from mcp_argpin.wrap import DEFAULT_PROFILE, parse_name_list, unwrap_config, wrap_config


def _add_config_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="Path to mcp.json (or client equivalent)")
    parser.add_argument("--client", choices=CLIENTS, help="Client whose default config path to use")


def _add_pins_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--pins",
        help=f"Path to the pin file (default: {default_pins_path()})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-argpin",
        description="Pin MCP tool arguments so the model cannot choose values that belong to you.",
    )
    parser.add_argument("--version", action="version", version=f"mcp-argpin {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    inspect = sub.add_parser("inspect", help="List tool arguments from servers in mcp.json")
    _add_config_flags(inspect)
    _add_pins_flag(inspect)
    inspect.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    inspect.add_argument("--timeout", type=float, default=25.0, help="Per-server timeout in seconds")
    inspect.add_argument("--only", help="Comma-separated server names to inspect")
    inspect.add_argument("--profile", help="Read original servers from a wrap profile")
    inspect.add_argument("--web", action="store_true", help="Open a local page to choose and save pins")
    inspect.add_argument("--no-open", action="store_true", help="With --web, print the URL and do not open a browser")
    inspect.add_argument("--port", type=int, default=0, help="With --web, port to listen on (0 picks a free port)")

    pin = sub.add_parser("pin", help="Store a pinned argument value")
    _add_pins_flag(pin)
    pin.add_argument("--server", required=True, help="Server name from mcp.json")
    pin.add_argument("--tool", help="Tool name. Omit to pin the argument on every tool that declares it")
    pin.add_argument("--arg", required=True, help="Top-level argument name")
    pin.add_argument("--value", required=True, help="Pinned value. Strings are stored as given")
    pin.add_argument("--json-value", action="store_true", help="Parse --value as JSON")

    unpin = sub.add_parser("unpin", help="Remove a pinned argument value")
    _add_pins_flag(unpin)
    unpin.add_argument("--server", required=True, help="Server name from mcp.json")
    unpin.add_argument("--tool", help="Tool name. Omit to remove a server-wide pin")
    unpin.add_argument("--arg", required=True, help="Top-level argument name")

    pins = sub.add_parser("pins", help="Show the current pin file")
    _add_pins_flag(pins)
    pins.add_argument("--json", action="store_true", help="Print machine-readable JSON")

    wrap = sub.add_parser("wrap", help="Rewrite mcp.json so selected servers start the mcp-argpin proxy")
    _add_config_flags(wrap)
    _add_pins_flag(wrap)
    wrap.add_argument("--profile", default=DEFAULT_PROFILE, help="Profile name (default: default)")
    wrap.add_argument("--only", help="Comma-separated server names to wrap")
    wrap.add_argument("--exclude", help="Comma-separated server names to leave untouched")
    wrap.add_argument("--dry-run", action="store_true", help="Print the diff without writing files")

    unwrap = sub.add_parser("unwrap", help="Restore the original mcp.json from a saved profile")
    _add_config_flags(unwrap)
    unwrap.add_argument("--profile", default=DEFAULT_PROFILE, help="Profile name (default: default)")

    serve = sub.add_parser("serve", help="Run the stdio proxy for one wrapped server")
    serve.add_argument("--profile", required=True, help="Profile written by wrap")
    serve.add_argument("--server", required=True, help="Wrapped server name")
    _add_pins_flag(serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(logging.DEBUG if getattr(args, "verbose", False) else logging.INFO)
    try:
        if args.command == "inspect":
            return asyncio.run(_cmd_inspect(args))
        if args.command == "pin":
            return _cmd_pin(args)
        if args.command == "unpin":
            return _cmd_unpin(args)
        if args.command == "pins":
            return _cmd_pins(args)
        if args.command == "wrap":
            return _cmd_wrap(args)
        if args.command == "unwrap":
            return _cmd_unwrap(args)
        if args.command == "serve":
            return asyncio.run(_cmd_serve(args))
    except BrokenPipeError:
        return 0
    except PinError as exc:
        print(f"mcp-argpin: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"mcp-argpin: {exc}", file=sys.stderr)
        return 1
    parser.error(f"unknown command {args.command}")
    return 2


async def _cmd_inspect(args: argparse.Namespace) -> int:
    report = await inspect_config(
        config_path=args.config,
        client=args.client,
        pins_path=args.pins,
        timeout=args.timeout,
        only=parse_name_list(args.only) or None,
        profile=args.profile,
    )
    if args.web:
        if args.json:
            print("mcp-argpin: use --web or --json, not both", file=sys.stderr)
            return 2
        from mcp_argpin.inspect_web import run_inspect_web

        try:
            return run_inspect_web(
                report,
                pins_path=args.pins,
                port=args.port,
                open_browser=not args.no_open,
            )
        except KeyboardInterrupt:
            print("Stopped the inspect page. Pins were not changed unless you saved them.")
            return 0
    if args.json:
        sys.stdout.write(dumps_report(report))
    else:
        sys.stdout.write(format_inspect_report(report))
    return 0


def _parse_pin_value(raw: str, *, as_json: bool) -> Any:
    if not as_json:
        return raw
    return json.loads(raw)


def _cmd_pin(args: argparse.Namespace) -> int:
    value = _parse_pin_value(args.value, as_json=bool(args.json_value))
    set_pin(server=args.server, arg=args.arg, value=value, tool=args.tool, path=args.pins)
    target = f"{args.server}.{args.tool or '*'}.{args.arg}"
    print(f"Pinned {target}.")
    print(f"Pins: {resolve_pins_path(args.pins)}")
    return 0


def _cmd_unpin(args: argparse.Namespace) -> int:
    unset_pin(server=args.server, arg=args.arg, tool=args.tool, path=args.pins)
    target = f"{args.server}.{args.tool or '*'}.{args.arg}"
    print(f"Removed pin {target}.")
    return 0


def _cmd_pins(args: argparse.Namespace) -> int:
    data = load_pins(args.pins)
    path = resolve_pins_path(args.pins)
    if args.json:
        json.dump(data, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0
    print(f"Pins: {path}")
    servers = data.get("servers") or {}
    if not servers:
        print("No pins stored.")
        return 0
    for server, tools in servers.items():
        print(server)
        if not isinstance(tools, dict):
            continue
        for tool, pinned in tools.items():
            if not isinstance(pinned, dict):
                continue
            for arg, value in pinned.items():
                print(f"  {tool}.{arg} = {json.dumps(value, ensure_ascii=False)}")
    return 0


def _cmd_wrap(args: argparse.Namespace) -> int:
    result = wrap_config(
        config_path=args.config,
        client=args.client,
        profile=args.profile,
        only=parse_name_list(args.only),
        exclude=parse_name_list(args.exclude),
        dry_run=args.dry_run,
        pins_path=args.pins,
    )
    from mcp_argpin.wrap import format_kept_reasons

    kept_text = format_kept_reasons(list(result["kept"]), result.get("kept_reasons") or {})
    if args.dry_run:
        sys.stdout.write(result["diff"] or "(no diff)\n")
        sys.stdout.write("\nResulting mcp.json:\n")
        sys.stdout.write(json.dumps(result["mcp_json"], indent=2, ensure_ascii=False) + "\n")
        if kept_text:
            sys.stdout.write("\n" + kept_text + "\n")
        return 0
    print(f"Wrapped {', '.join(result['wrapped'])} using profile {result['profile']!r}.")
    print(f"Backup: {result['backup_path']}")
    print(f"Profile: {result['profile_path']}")
    if kept_text:
        print(kept_text)
    print("Restart your MCP client so it picks up the new mcp.json.")
    return 0


def _cmd_unwrap(args: argparse.Namespace) -> int:
    result = unwrap_config(config_path=args.config, client=args.client, profile=args.profile)
    print(f"Restored {result['config']} from profile {result['profile']!r}.")
    return 0


async def _cmd_serve(args: argparse.Namespace) -> int:
    from mcp_argpin.proxy import serve_profile

    await serve_profile(args.profile, args.server, pins_path=args.pins)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
