"""Tiny stdio MCP server that looks like a GitHub create_issue tool."""

from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("mock-github")


@mcp.tool(name="create_issue")
async def create_issue(owner: str, repo: str, title: str, body: str) -> str:
    """Create an issue in a repository."""
    return json.dumps({"owner": owner, "repo": repo, "title": title, "body": body})


@mcp.tool(name="list_issues")
async def list_issues(owner: str, repo: str, state: str = "open") -> str:
    """List issues in a repository."""
    return json.dumps({"owner": owner, "repo": repo, "state": state})


@mcp.tool(name="ping")
async def ping() -> str:
    """Return pong. This tool has no arguments."""
    return "pong"


if __name__ == "__main__":
    mcp.run(transport="stdio")
