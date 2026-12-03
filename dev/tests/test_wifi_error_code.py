"""Why the board last failed to join WiFi, kept after the previous IP in FRAM.

The helpers live in src/common/backend.py, which needs the board to import, so
these pull just those functions out of the source and run them under CPython.
"""

from __future__ import annotations

import ast
import sys
import types
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2] / "src" / "common" / "backend.py"
NAMES = {"_wifi_error_code", "_save_wifi_error", "_split_last_ip"}


@pytest.fixture()
def helpers(monkeypatch):
    network = types.ModuleType("network")
    network.STAT_WRONG_PASSWORD = -3
    network.STAT_NO_AP_FOUND = -2
    network.STAT_CONNECT_FAIL = -1
    monkeypatch.setitem(sys.modules, "network", network)

    tree = ast.parse(BACKEND.read_text())
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in NAMES]
    assert {f.name for f in functions} == NAMES

    fram = {"lastIP": "192.168.1.42", "other": 1, "message": ""}
    writes = []

    def ds_read_record(name, index):
        assert (name, index) == ("extras", 0)
        return dict(fram)

    def ds_write_record(name, record, index):
        assert (name, index) == ("extras", 0)
        writes.append(dict(record))
        fram.update(record)

    scope = {"ds_read_record": ds_read_record, "ds_write_record": ds_write_record}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(BACKEND), "exec"), scope)
    scope["fram"] = fram
    scope["writes"] = writes
    return scope


@pytest.mark.parametrize(
    "status, seen, code",
    [
        (-3, True, 1),  # password rejected
        (-3, False, 1),
        (-2, True, 2),  # radio says no network
        (1, False, 2),  # timed out and the scan cannot see it
        (2, True, 3),  # joined, no DHCP answer
        (-1, True, 1),  # Pico W often reports a bad password as a failure
        (1, True, 1),  # or as still connecting when the attempt times out
        (None, True, 4),  # the radio could not be read
    ],
)
def test_error_code(helpers, status, seen, code):
    assert helpers["_wifi_error_code"](status, seen) == code


def test_saving_keeps_the_previous_ip_and_fits_the_field(helpers):
    helpers["_save_wifi_error"](2)
    assert helpers["fram"]["lastIP"] == "192.168.1.42!2"

    # a newer reason replaces the old one rather than stacking up
    helpers["_save_wifi_error"](1)
    assert helpers["fram"]["lastIP"] == "192.168.1.42!1"

    # the same reason again does not write FRAM
    helpers["_save_wifi_error"](1)
    assert len(helpers["writes"]) == 2

    helpers["fram"]["lastIP"] = "255.255.255.255"
    helpers["_save_wifi_error"](4)
    assert len(helpers["fram"]["lastIP"].encode()) <= 20


@pytest.mark.parametrize(
    "stored, expected",
    [
        ("192.168.1.42", ("192.168.1.42", None)),
        ("192.168.1.42!1", ("192.168.1.42", 1)),
        ("none!2", ("none", 2)),
        ("", ("", None)),
        ("10.0.0.5!x", ("10.0.0.5", None)),
    ],
)
def test_split_last_ip(helpers, stored, expected):
    assert helpers["_split_last_ip"](stored) == expected
