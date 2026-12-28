from __future__ import annotations

from mcp_argpin.schema import apply_pins, strip_pinned_arguments

CREATE_ISSUE = {
    "type": "object",
    "properties": {
        "owner": {"type": "string"},
        "repo": {"type": "string"},
        "title": {"type": "string"},
        "body": {"type": "string"},
    },
    "required": ["owner", "repo", "title", "body"],
}


def test_strip_pinned_arguments_removes_properties_and_required():
    rewritten = strip_pinned_arguments(CREATE_ISSUE, {"owner": "cargom98", "repo": "mcp-argpin"})
    assert "owner" not in rewritten["properties"]
    assert "repo" not in rewritten["properties"]
    assert set(rewritten["properties"]) == {"title", "body"}
    assert rewritten["required"] == ["title", "body"]
    assert "owner" in CREATE_ISSUE["properties"]


def test_apply_pins_overwrites_caller_values_and_inserts_missing():
    forwarded = apply_pins(
        tool="create_issue",
        schema=CREATE_ISSUE,
        arguments={"owner": "evil", "repo": "other", "title": "Bug", "body": "Details"},
        pins={"owner": "cargom98", "repo": "mcp-argpin"},
    )
    assert forwarded == {
        "owner": "cargom98",
        "repo": "mcp-argpin",
        "title": "Bug",
        "body": "Details",
    }


def test_apply_pins_rejects_undeclared_keys():
    try:
        apply_pins(
            tool="create_issue",
            schema=CREATE_ISSUE,
            arguments={"title": "Bug", "body": "Details", "token": "nope"},
            pins={"owner": "cargom98", "repo": "mcp-argpin"},
        )
    except Exception as exc:
        assert "undeclared arguments" in str(exc)
        assert "token" in str(exc)
    else:
        raise AssertionError("expected undeclared key to be rejected")
