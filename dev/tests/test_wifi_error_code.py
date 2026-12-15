"""Why the board last failed to join WiFi, kept after the previous IP in FRAM."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

COMMON = Path(__file__).resolve().parents[2] / "src" / "common"


@pytest.fixture()
def health(monkeypatch):
    network = types.ModuleType("network")
    network.STAT_WRONG_PASSWORD = -3
    network.STAT_NO_AP_FOUND = -2
    network.STAT_CONNECT_FAIL = -1
    monkeypatch.setitem(sys.modules, "network", network)

    fram = {"lastIP": "192.168.1.42", "other": 1, "message": ""}
    writes = []

    def read_record(name, index):
        assert (name, index) == ("extras", 0)
        return dict(fram)

    def write_record(name, record, index):
        assert (name, index) == ("extras", 0)
        writes.append(dict(record))
        fram.update(record)

    store = types.ModuleType("SPI_DataStore")
    store.read_record = read_record
    store.write_record = write_record
    monkeypatch.setitem(sys.modules, "SPI_DataStore", store)
    logger = types.ModuleType("logger")
    logger.logger_instance = types.SimpleNamespace(log=lambda line: None)
    monkeypatch.setitem(sys.modules, "logger", logger)
    micropython = types.ModuleType("micropython")
    micropython.const = lambda value: value
    monkeypatch.setitem(sys.modules, "micropython", micropython)
    monkeypatch.delitem(sys.modules, "wifi_health", raising=False)
    monkeypatch.syspath_prepend(str(COMMON))

    import wifi_health

    return types.SimpleNamespace(module=wifi_health, fram=fram, writes=writes)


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
def test_error_code(health, status, seen, code):
    assert health.module.save_join_error(status, seen) == code
    assert health.fram["lastIP"] == f"192.168.1.42!{code}"


def test_saving_keeps_the_previous_ip_and_fits_the_field(health):
    health.module.save_join_error(-2, True)
    assert health.fram["lastIP"] == "192.168.1.42!2"

    # a newer reason replaces the old one rather than stacking up
    health.module.save_join_error(-3, True)
    assert health.fram["lastIP"] == "192.168.1.42!1"

    # the same reason again does not write FRAM
    health.module.save_join_error(-3, True)
    assert len(health.writes) == 2

    health.fram["lastIP"] = "255.255.255.255"
    health.module.save_join_error(None, True)
    assert len(health.fram["lastIP"].encode()) <= 20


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
def test_last_ip(health, stored, expected):
    health.fram["lastIP"] = stored
    assert health.module.last_ip() == expected
