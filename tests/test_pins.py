from __future__ import annotations

import json

import pytest

from mcp_argpin.pins import PinError, load_pins, set_pin


def test_set_pin_writes_scope_values(argpin_home):
    set_pin(server="github", arg="owner", value="cargom98")
    set_pin(server="github", arg="repo", value="mcp-argpin")
    data = load_pins()
    assert data["servers"]["github"]["*"]["owner"] == "cargom98"
    assert data["servers"]["github"]["*"]["repo"] == "mcp-argpin"
    pins_path = argpin_home / "pins.json"
    assert pins_path.is_file()
    stored = json.loads(pins_path.read_text(encoding="utf-8"))
    assert stored["servers"]["github"]["*"]["owner"] == "cargom98"


def test_secret_looking_pin_names_are_refused(argpin_home):
    with pytest.raises(PinError, match="not secrets"):
        set_pin(server="github", arg="api_key", value="abc")
    assert not (argpin_home / "pins.json").exists()


def test_nested_pin_names_are_refused():
    with pytest.raises(PinError, match="top-level"):
        set_pin(server="github", arg="repo.owner", value="cargom98")
