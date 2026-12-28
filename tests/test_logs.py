from __future__ import annotations

import logging

from mcp_argpin.schema import apply_pins


def test_overwrite_log_omits_argument_values(caplog):
    schema = {
        "type": "object",
        "properties": {
            "owner": {"type": "string"},
            "title": {"type": "string"},
        },
        "required": ["owner", "title"],
    }
    with caplog.at_level(logging.INFO, logger="mcp_argpin.schema"):
        apply_pins(
            tool="create_issue",
            schema=schema,
            arguments={"owner": "caller-owner-VALUE", "title": "Secret Title"},
            pins={"owner": "pinned-owner-VALUE"},
        )
    text = caplog.text
    assert "overwrote pinned argument owner on tool create_issue" in text
    assert "caller-owner-VALUE" not in text
    assert "pinned-owner-VALUE" not in text
    assert "Secret Title" not in text
