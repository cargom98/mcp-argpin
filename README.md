# mcp-argpin

Pin MCP tool arguments so the model cannot choose values that belong to you.

`mcp-argpin` is a Python 3.11+ CLI for macOS, Windows, and Linux. It reads the `mcp.json` you already have, lists tool arguments, and can wrap a local stdio server behind a proxy. The proxy removes pinned arguments from the schema the model sees. On `tools/call`, a caller-supplied value for a pinned name is dropped and the pinned value is inserted.

This is part 3 of a series. [fastmcp-apikey-oauth](https://github.com/cargom98/fastmcp-apikey-oauth) kept API keys out of `mcp.json`. [mcptidy](https://github.com/cargom98/mcptidy) reduced tool-catalog token bloat. `mcp-argpin` keeps scope values such as `owner` and `repo` out of the model's hands on servers you did not write.

Read the full design rationale and threat model in [Pin MCP Tool Arguments With mcp-argpin](https://www.gomezmera.io/blog/pin-mcp-tool-arguments-with-mcp-argpin/) on gomezmera.io.

## Installation

Python 3.11+ is required. Install the published package from PyPI:

```bash
pip install mcp-argpin
```

If `pip` is not on your PATH, use `python3 -m pip install mcp-argpin` on macOS and Linux, or `py -m pip install mcp-argpin` on Windows.

Upgrade an existing install:

```bash
pip install --upgrade mcp-argpin
```

Use the same `python3 -m pip` or `py -m pip` form for the upgrade if that is how you installed.

From a checkout:

```bash
pip install -e .
```

## Usage

### 1. Inspect tool arguments

```bash
mcp-argpin inspect --config ~/.cursor/mcp.json
mcp-argpin inspect --config ~/.cursor/mcp.json --json
```

`inspect` connects to each local stdio server and lists tool arguments. Names that usually scope a call, such as `project`, `tenant`, `account`, `owner`, `repo`, or a root path, are marked `suggested`. `inspect` never writes a pin.

Remote HTTP servers are listed and skipped. Connecting to them is optional and out of scope for this version.

To choose pins in a browser:

```bash
mcp-argpin inspect --config ~/.cursor/mcp.json --web
mcp-argpin inspect --client kiro --web
```

`--web` starts a local page on `127.0.0.1`, prints the URL, and opens a browser. Use `--no-open` to print the URL only, and `--port` to pick a port. The page works with the same `--config` and `--client` paths as text inspect, including Kiro's `~/.kiro/settings/mcp.json` or a workspace `.kiro/settings/mcp.json`.

On the page you can move between servers and tools, filter to suggested arguments, and fill a value from schema hints such as defaults, enums, or examples. Suggestions never select or save a pin. Check the arguments you want, enter or pick a value, then confirm. Saving writes through the same pin-file rules as `mcp-argpin pin`: user-only permissions, secret-looking names and values refused, and logs that omit pinned values. Stop the page with Ctrl+C. Then wrap as usual.

### 2. Pin the values that belong to you

```bash
mcp-argpin pin --server github --arg owner --value cargom98
mcp-argpin pin --server github --arg repo --value mcp-argpin
mcp-argpin pins
```

Pins are stored in `~/.mcp-argpin/pins.json` with user-only permissions. Omit `--tool` to pin an argument on every tool that declares that top-level name. Pass `--tool create_issue` to pin one tool.

You can also edit the pin file:

```json
{
  "version": 1,
  "servers": {
    "github": {
      "*": {
        "owner": "cargom98",
        "repo": "mcp-argpin"
      }
    }
  }
}
```

Pin files hold scope values. Secret-looking names such as `token` or `api_key` are refused. Secret injection is out of scope unless a later version stores the secret in the OS keychain.

### 3. Wrap, then restart the client

```bash
mcp-argpin wrap --config ~/.cursor/mcp.json --dry-run
mcp-argpin wrap --config ~/.cursor/mcp.json
mcp-argpin unwrap --config ~/.cursor/mcp.json
```

`wrap` rewrites each selected stdio server so the client starts the proxy:

```json
{
  "mcpServers": {
    "github": {
      "command": "mcp-argpin",
      "args": ["serve", "--profile", "default", "--server", "github"]
    }
  }
}
```

Install the CLI so the MCP client can start `mcp-argpin`. Wrap writes `mcp-argpin` as the command, so that executable must be on PATH.

The original file is saved under `~/.mcp-argpin/backups/` and in `~/.mcp-argpin/profiles/default.json`. Writes are atomic and user-only. Symlinked config files are refused. `unwrap` restores the original `mcp.json`.

If the pin file already names servers, `wrap` rewrites those servers. Pass `--only github` to wrap a server before any pins exist. Servers with no matching pins stay unwrapped.

## create_issue example

A GitHub `create_issue` tool declares `owner`, `repo`, `title`, and `body`. After you pin `owner` and `repo`, the model sees only `title` and `body`.

The model may still send `owner` or `repo`. The proxy drops those caller values and inserts the pinned values. The pinned value wins.

## Composition with mcptidy

Wrap each upstream server with `mcp-argpin` first. Then let `mcptidy` wrap those proxies. Do not modify mcptidy.

```bash
mcp-argpin pin --server github --arg owner --value cargom98
mcp-argpin pin --server github --arg repo --value mcp-argpin
mcp-argpin wrap --config ~/.cursor/mcp.json
mcptidy wrap --config ~/.cursor/mcp.json
```

After both wraps, the client starts `mcptidy serve`. mcptidy starts each `mcp-argpin serve` proxy, and each proxy starts the original server. Unwrap in reverse order: `mcptidy unwrap`, then `mcp-argpin unwrap`.

## Limits

- The upstream server still receives the pinned value inside `arguments`. It cannot tell that the proxy set the value.
- Version 0.1 pins top-level arguments only. Nested pins are out of scope.
- Undeclared top-level keys are rejected and are not forwarded.
- Local stdio servers are required. Remote HTTP is optional and not proxied in this version.
- Pin files are not a secret store. Do not put tokens or passwords in them.
- Overwrite logs name the argument and the tool. They do not store argument values.

## Commands

| Command | Purpose |
| --- | --- |
| `inspect` | Connect to configured servers and list tool arguments. `--web` opens a local page for choosing pins |
| `pin` / `unpin` / `pins` | Edit the pin file |
| `wrap` / `unwrap` | Rewrite or restore `mcp.json` |
| `serve` | Run the stdio proxy for one wrapped server |

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check src tests
```

## License

MIT. Copyright 2026 Carlos Gomez.
