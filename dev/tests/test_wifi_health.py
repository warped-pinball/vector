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
    assert health.status() == {"failed_sends": 0, "radio_restarts": 0}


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
