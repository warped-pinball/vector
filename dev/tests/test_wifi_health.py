"""The wifi radio restart, and the downloads that used to flood the network stack.

A board in the field stayed joined to wifi while every send failed with -1,
right after an out of memory error, and only a power cycle brought it back.
These run the board's own modules under CPython with the hardware stood in.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


class _Clock:
    def __init__(self):
        self.now = 0

    def ticks_ms(self):
        return self.now

    @staticmethod
    def ticks_diff(a, b):
        return a - b

    @staticmethod
    def ticks_add(a, b):
        return a + b


class _Log:
    def __init__(self):
        self.lines = []

    def log(self, line):
        self.lines.append(line)


@pytest.fixture()
def health(monkeypatch):
    import time

    clock = _Clock()
    log = _Log()
    monkeypatch.setattr(time, "ticks_ms", clock.ticks_ms, raising=False)
    monkeypatch.setattr(time, "ticks_diff", clock.ticks_diff, raising=False)
    monkeypatch.setattr(time, "ticks_add", clock.ticks_add, raising=False)
    monkeypatch.setattr(time, "sleep_ms", lambda _: None, raising=False)
    logger = types.ModuleType("logger")
    logger.logger_instance = log
    monkeypatch.setitem(sys.modules, "logger", logger)
    micropython = types.ModuleType("micropython")
    micropython.const = lambda value: value
    monkeypatch.setitem(sys.modules, "micropython", micropython)
    monkeypatch.delitem(sys.modules, "wifi_health", raising=False)
    monkeypatch.syspath_prepend(str(REPO_ROOT / "src" / "common"))

    import wifi_health

    restarts = []
    monkeypatch.setattr(wifi_health, "restart_radio", lambda: restarts.append(clock.now))
    wifi_health.clock = clock
    wifi_health.log_lines = log.lines
    wifi_health.restarts = restarts
    yield wifi_health
    sys.modules.pop("wifi_health", None)


def _fail(health, times, code=-1, step_ms=15000):
    for _ in range(times):
        health.note_send_error(OSError(code))
        health.clock.now += step_ms
        health.check()


def test_a_few_failed_sends_do_not_restart_the_radio(health):
    _fail(health, 3)
    assert health.restarts == []


def test_radio_restarts_after_a_minute_of_failed_sends(health):
    _fail(health, 4)
    assert len(health.restarts) == 1
    assert any("restarting radio" in line for line in health.log_lines)


def test_a_router_that_is_down_is_left_to_the_wifi_check(health):
    _fail(health, 20, code=113)  # EHOSTUNREACH
    assert health.restarts == []


def test_out_of_memory_counts(health):
    _fail(health, 4, code=12)
    assert len(health.restarts) == 1


def test_a_good_send_clears_the_count(health):
    _fail(health, 3)
    health.note_send_ok()
    _fail(health, 3)
    assert health.restarts == []


def test_retries_wait_longer_each_time(health):
    _fail(health, 400)  # 100 minutes of failures
    gaps = [b - a for a, b in zip(health.restarts, health.restarts[1:])]
    assert gaps[0] >= 60000
    assert gaps == sorted(gaps)
    assert max(gaps) <= 900000 + 15000
    assert len(health.restarts) < 15


def test_the_log_is_not_filled_while_the_radio_is_down(health):
    _fail(health, 400)
    assert len(health.log_lines) == 1 + len(health.restarts)


def test_recovery_is_logged_once(health):
    _fail(health, 4)
    health.note_send_ok()
    health.note_send_ok()
    assert sum("sending again" in line for line in health.log_lines) == 1
    status = health.status()
    assert status["failed_sends"] == 0 and status["radio_restarts"] == 0


def test_log_download_comes_in_chunks_and_keeps_every_byte(monkeypatch):
    start, length = 0x2400, 0x1FFF
    store = bytearray(0x10000)

    def read(address, count):
        return bytes(store[address : address + count])

    spi_store = types.ModuleType("SPI_Store")
    spi_store.read = read
    spi_store.write = lambda address, data: store.__setitem__(slice(address, address + len(data)), data)
    monkeypatch.setitem(sys.modules, "SPI_Store", spi_store)
    monkeypatch.delitem(sys.modules, "FramMap", raising=False)
    monkeypatch.delitem(sys.modules, "logger", raising=False)
    monkeypatch.syspath_prepend(str(REPO_ROOT / "src" / "common"))

    import logger

    try:
        end = start + length - 16
        for address in range(start, end):
            store[address] = 65 + (address % 26)
        # the oldest byte is mid region, so the download has to wrap
        logger.logger_instance.NextWriteAddress = start + 1000

        chunks = list(logger.logger_instance.get_logs_stream())

        expected = bytes(store[start + 1000 : end]) + bytes(store[start : start + 1000])
        assert b"".join(chunks) == expected
        assert len(chunks) < 40
    finally:
        sys.modules.pop("logger", None)


class _Wlan:
    connected = True
    ip = "10.0.0.5"
    fail_connect = False
    calls = []

    def __init__(self, _itf=None):
        pass

    def ifconfig(self):
        return (_Wlan.ip, "", "", "")

    def isconnected(self):
        return _Wlan.connected

    def disconnect(self):
        _Wlan.calls.append("disconnect")

    def deinit(self):
        _Wlan.calls.append("deinit")
        _Wlan.connected = False

    def active(self, on):
        _Wlan.calls.append(f"active {on}")

    def config(self, **_):
        pass

    def connect(self, ssid, password):
        if _Wlan.fail_connect:
            raise OSError(1)
        _Wlan.calls.append(f"connect {ssid}")


@pytest.fixture()
def radio(health, monkeypatch):
    """wifi_health with its real restart_radio, against a stand in radio."""
    import importlib

    _Wlan.connected, _Wlan.ip, _Wlan.fail_connect, _Wlan.calls = True, "10.0.0.5", False, []
    saved = []

    class _Sock:
        closed = False

        def close(self):
            self.closed = True

    discovery = types.ModuleType("discovery")
    discovery.send_sock, discovery.recv_sock = _Sock(), _Sock()
    store = types.ModuleType("SPI_DataStore")
    store.read_record = lambda *_: {"ssid": "bench", "password": "secret"}
    store.writeIP = saved.append
    display = types.ModuleType("displayMessage")
    display.init = lambda ip: saved.append("display init " + ip)  # writes machine memory: must not be called
    display.localCopyIp = "10.0.0.5"
    faults = types.ModuleType("faults")
    faults.ALL_WIFI = "WIFI"
    faults.raised = set()
    faults.fault_is_raised = lambda fault: fault in faults.raised
    faults.clear_fault = faults.raised.discard
    led = types.ModuleType("Pico_Led")
    led.on = lambda: saved.append("led on")
    for name, module in (("faults", faults), ("Pico_Led", led)):
        monkeypatch.setitem(sys.modules, name, module)
    network = types.ModuleType("network")
    network.WLAN, network.STA_IF = _Wlan, 0
    for name, module in (("discovery", discovery), ("SPI_DataStore", store), ("displayMessage", display), ("network", network)):
        monkeypatch.setitem(sys.modules, name, module)

    clock, log_lines = health.clock, health.log_lines
    fresh = importlib.reload(health)
    fresh.clock, fresh.log_lines, fresh.saved, fresh.discovery = clock, log_lines, saved, discovery
    return fresh


def test_restart_powers_the_chip_down_and_rejoins(radio):
    radio.restart_radio()
    assert _Wlan.calls == ["disconnect", "deinit", "active True", "connect bench"]
    assert radio.discovery.send_sock is None and radio.discovery.recv_sock is None
    assert radio.status()["radio_restart_count"] == 1
    assert radio.status()["radio_restart_error"] is None


def test_a_failed_restart_is_reported(radio):
    _Wlan.fail_connect = True
    radio.restart_radio()
    assert radio.status()["radio_restart_error"]


def test_a_new_address_after_the_rejoin_is_saved_and_shown(radio):
    radio.restart_radio()
    radio.check()  # still joining
    assert radio.saved == []
    _Wlan.connected, _Wlan.ip = True, "10.0.0.9"
    radio.check()
    radio.check()
    # the address is remembered for the display, never written into machine memory mid game
    assert radio.saved == ["led on", "10.0.0.9"]
    assert sys.modules["displayMessage"].localCopyIp == "10.0.0.9"


def test_a_rejoin_clears_a_wifi_fault_raised_while_the_radio_was_down(radio):
    radio.restart_radio()
    sys.modules["faults"].raised.add("WIFI")
    _Wlan.connected = True
    radio.check()
    assert sys.modules["faults"].raised == set()
    assert "led on" in radio.saved


def test_the_same_address_after_the_rejoin_changes_nothing(radio):
    radio.restart_radio()
    _Wlan.connected = True
    radio.check()
    assert radio.saved == ["led on"]  # no address written, nothing sent to the display


class _SnapshotWlan:
    """A radio that is joined and still answers questions, or one that has stopped answering."""

    def __init__(self, answers):
        self.answers = answers

    def status(self, what=None):
        if not self.answers:
            raise OSError("ioctl timeout")
        return -47 if what == "rssi" else 3

    def isconnected(self):
        return True

    def config(self, what):
        if not self.answers:
            raise OSError("ioctl timeout")
        return 6


def _network(monkeypatch, answers):
    network = types.ModuleType("network")
    network.STA_IF = 0
    network.WLAN = lambda _: _SnapshotWlan(answers)
    monkeypatch.setitem(sys.modules, "network", network)


def test_the_first_failed_send_logs_what_the_radio_reports(health, monkeypatch):
    _network(monkeypatch, answers=True)
    _fail(health, 3)
    lines = [line for line in health.log_lines if "radio is not sending" in line]
    assert len(lines) == 1  # once per failure, not once per failed send
    assert "link=3 joined=True rssi=-47 channel=6" in lines[0]


def test_the_snapshot_shows_a_radio_that_has_stopped_answering(health, monkeypatch):
    _network(monkeypatch, answers=False)
    _fail(health, 1)
    line = next(line for line in health.log_lines if "radio is not sending" in line)
    assert "link=!ioctl timeout" in line and "joined=True" in line


def test_a_snapshot_that_cannot_be_taken_does_not_stop_the_count(health, monkeypatch):
    monkeypatch.setitem(sys.modules, "network", None)  # import raises
    _fail(health, 4)
    assert len(health.restarts) == 1
