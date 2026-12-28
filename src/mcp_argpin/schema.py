"""Rewrite tool schemas and apply pinned argument values."""

from __future__ import annotations

import copy
from typing import Any

from mcp_argpin.log import get_logger
from mcp_argpin.pins import looks_like_secret_value

log = get_logger("mcp_argpin.schema")

SCOPE_NAMES = frozenset(
    {
        "project",
        "project_id",
        "projectid",
        "tenant",
        "tenant_id",
        "tenantid",
        "account",
        "account_id",
        "accountid",
        "owner",
        "repo",
        "repository",
        "organization",
        "org",
        "org_id",
        "workspace",
        "workspace_id",
        "namespace",
        "root",
        "root_path",
        "rootpath",
        "path",
        "directory",
        "cwd",
        "bucket",
        "region",
        "cluster",
        "subscription",
        "team",
        "group",
    }
)


class ArgumentError(ValueError):
    """A tools/call payload cannot be forwarded."""


def schema_properties(schema: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {}
    properties = schema.get("properties")
    return properties if isinstance(properties, dict) else {}


def schema_required(schema: dict[str, Any] | None) -> list[str]:
    if not isinstance(schema, dict):
        return []
    required = schema.get("required")
    if not isinstance(required, list):
        return []
    return [str(item) for item in required]


def applicable_pins(schema: dict[str, Any] | None, pins: dict[str, Any]) -> dict[str, Any]:
    """Keep pins whose names are declared as top-level properties on this tool."""

    declared = schema_properties(schema)
    if not declared:
        return {}
    return {name: value for name, value in pins.items() if name in declared}


def strip_pinned_arguments(schema: dict[str, Any] | None, pins: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``schema`` with pinned top-level arguments removed."""

    rewritten = copy.deepcopy(schema) if isinstance(schema, dict) else {"type": "object", "properties": {}}
    applied = applicable_pins(rewritten, pins)
    if not applied:
        return rewritten
    properties = rewritten.get("properties")
    if isinstance(properties, dict):
        for name in applied:
            properties.pop(name, None)
    required = rewritten.get("required")
    if isinstance(required, list):
        rewritten["required"] = [item for item in required if item not in applied]
    return rewritten


def apply_pins(
    *,
    tool: str,
    schema: dict[str, Any] | None,
    arguments: dict[str, Any] | None,
    pins: dict[str, Any],
) -> dict[str, Any]:
    """Drop caller values for pinned names, insert the pinned values, and reject undeclared keys."""

    incoming = {} if arguments is None else arguments
    if not isinstance(incoming, dict):
        raise ArgumentError("arguments must be a JSON object")
    declared = schema_properties(schema)
    applied = applicable_pins(schema, pins)
    unknown = [key for key in incoming if key not in declared]
    if unknown:
        raise ArgumentError("undeclared arguments: " + ", ".join(sorted(unknown)))
    forwarded: dict[str, Any] = {}
    for key, value in incoming.items():
        if key in applied:
            log.info("overwrote pinned argument %s on tool %s", key, tool)
            continue
        forwarded[key] = value
    for key, value in applied.items():
        if key not in incoming:
            log.info("applied pinned argument %s on tool %s", key, tool)
        forwarded[key] = value
    return forwarded


def argument_rows(schema: dict[str, Any] | None, pins: dict[str, Any]) -> list[dict[str, Any]]:
    properties = schema_properties(schema)
    required = set(schema_required(schema))
    applied = applicable_pins(schema, pins)
    rows: list[dict[str, Any]] = []
    for name, field in properties.items():
        field_schema = field if isinstance(field, dict) else {}
        rows.append(
            {
                "name": name,
                "type": field_schema.get("type"),
                "required": name in required,
                "suggested": is_scope_name(name),
                "pinned": name in applied,
                "description": field_schema.get("description"),
                "suggestions": schema_value_suggestions(field_schema),
            }
        )
    return rows


def schema_value_suggestions(field_schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return schema-provided value hints. These are suggestions only."""

    if not isinstance(field_schema, dict):
        return []
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(value: Any, source: str) -> None:
        if isinstance(value, (dict, list)):
            return
        if value is not None and not isinstance(value, (str, int, float, bool)):
            return
        if looks_like_secret_value(value):
            return
        key = json_suggestion_key(value)
        if key in seen:
            return
        seen.add(key)
        found.append({"value": value, "source": source})

    if "const" in field_schema:
        _add(field_schema.get("const"), "const")
    enum = field_schema.get("enum")
    if isinstance(enum, list):
        for item in enum:
            _add(item, "enum")
    if "default" in field_schema:
        _add(field_schema.get("default"), "default")
    examples = field_schema.get("examples")
    if isinstance(examples, list):
        for item in examples:
            _add(item, "example")
    if "example" in field_schema:
        _add(field_schema.get("example"), "example")
    return found


def json_suggestion_key(value: Any) -> str:
    if isinstance(value, bool):
        return f"bool:{value}"
    if value is None:
        return "null"
    return f"{type(value).__name__}:{value}"


def is_scope_name(name: str) -> bool:
    lowered = name.lower().replace("-", "_")
    if lowered in SCOPE_NAMES:
        return True
    compact = lowered.replace("_", "")
    return compact in SCOPE_NAMES
