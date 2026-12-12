import sys
import types
from pathlib import Path

import pytest

COMMON_SRC = str(Path(__file__).resolve().parents[2] / "src" / "common")


_RECORD_START = 100


@pytest.fixture
def fram():
    """A blank 1 KB FRAM.  The webhook record starts at _RECORD_START."""
    return bytearray(1024)


@pytest.fixture
def webhook(monkeypatch, tmp_path, fram):
    """Import src/common/webhook.py under CPython with the MicroPython bits stubbed."""
    micropython = types.ModuleType("micropython")
    micropython.const = lambda value: value
    monkeypatch.setitem(sys.modules, "micropython", micropython)

    origin = types.ModuleType("origin")
    origin.get_machine_id = lambda: "deadbeef"
    monkeypatch.setitem(sys.modules, "origin", origin)

    spi_store = types.ModuleType("SPI_Store")
    spi_store.read = lambda address, nbytes: bytes(fram[address : address + nbytes])
    spi_store.write = lambda address, data: fram.__setitem__(slice(address, address + len(data)), data)
    monkeypatch.setitem(sys.modules, "SPI_Store", spi_store)

    data_store = types.ModuleType("SPI_DataStore")
    data_store.memory_map = {"webhook": {"start": _RECORD_START, "size": 225, "count": 1}}
    monkeypatch.setitem(sys.modules, "SPI_DataStore", data_store)

    monkeypatch.setitem(sys.modules, "ujson", __import__("json"))
    monkeypatch.setitem(sys.modules, "ubinascii", __import__("binascii"))
    monkeypatch.syspath_prepend(COMMON_SRC)
    # Importing from src/ must not leave a __pycache__ there for the build to copy onto the board
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.chdir(tmp_path)
    sys.modules.pop("webhook", None)
    import webhook as module

    yield module
    sys.modules.pop("webhook", None)


def test_parse_url_defaults_port_and_path(webhook):
    assert webhook.parse_url("https://example.com") == (True, "example.com", 443, "/")
    assert webhook.parse_url("https://example.com:8443/hooks/vector?x=1") == (True, "example.com", 8443, "/hooks/vector?x=1")
    assert webhook.parse_url("http://example.com") == (False, "example.com", 80, "/")
    assert webhook.parse_url("http://192.168.1.10:8080/hook") == (False, "192.168.1.10", 8080, "/hook")


@pytest.mark.parametrize("url", ["ftp://example.com/hook", "https:///hook", "http:///hook", "example.com"])
def test_parse_url_rejects_other_schemes_and_empty_hosts(webhook, url):
    with pytest.raises(ValueError):
        webhook.parse_url(url)


def test_send_does_nothing_without_a_target(webhook):
    webhook.send("reset")
    assert webhook.get_status()["queued"] == 0


def test_record_fits_its_fram_slot(webhook):
    from struct import calcsize

    assert calcsize(webhook._RECORD_FORMAT) == 225


@pytest.mark.parametrize("fill", [0x00, 0xFF, 0x57])
def test_fram_that_never_held_a_webhook_reads_as_none(webhook, fram, fill):
    fram[:] = bytes([fill]) * len(fram)
    assert webhook.get_status()["url"] is None


def test_too_long_url_or_secret_is_refused(webhook):
    with pytest.raises(ValueError):
        webhook.set_target("https://example.com/" + "a" * webhook.MAX_URL_LENGTH, "s3cret")
    with pytest.raises(ValueError):
        webhook.set_target("https://example.com/hook", "s" * (webhook.MAX_SECRET_LENGTH + 1))
    assert webhook.get_status()["url"] is None


def test_longest_url_and_secret_round_trip(webhook):
    url = "https://example.com/" + "a" * (webhook.MAX_URL_LENGTH - len("https://example.com/"))
    webhook.set_target(url, "s" * webhook.MAX_SECRET_LENGTH)

    webhook._loaded = False
    assert webhook.get_status()["url"] == url
    assert webhook._secret == b"s" * webhook.MAX_SECRET_LENGTH


def test_release_memory_empties_the_queue(webhook):
    webhook.set_target("https://example.com/hook", "s3cret")
    webhook.send("reset")
    webhook.release_memory()
    assert webhook.get_status()["queued"] == 0


def test_target_survives_a_fresh_import_and_clear_forgets_it(webhook):
    webhook.set_target("https://example.com/hook", "s3cret")

    webhook._loaded = False
    webhook._url = None
    assert webhook.get_status()["url"] == "https://example.com/hook"
    assert "s3cret" not in str(webhook.get_status())

    webhook.clear_target()
    webhook._loaded = False
    assert webhook.get_status()["url"] is None


def test_send_numbers_messages_and_drops_the_oldest_when_full(webhook):
    import json

    webhook.set_target("https://example.com/hook", "s3cret")
    for i in range(webhook._MAX_QUEUE + 2):
        webhook.send("end_of_game", {"game_num": i})

    bodies = [json.loads(entry[0]) for entry in webhook._queue]
    assert len(bodies) == webhook._MAX_QUEUE
    assert bodies[0]["n"] == 3
    boot = bodies[-1].pop("boot")
    assert len(boot) == 8 and all(body.get("boot", boot) == boot for body in bodies)
    assert bodies[-1] == {"machine_id": "deadbeef", "type": "end_of_game", "n": webhook._MAX_QUEUE + 2, "data": {"game_num": webhook._MAX_QUEUE + 1}}


class FakeStream:
    """Stands in for the uasyncio stream pair: records what is written, replays ``reply``."""

    def __init__(self, reply):
        self.reply = reply
        self.written = b""
        self.bytes_read = 0
        self.closed = False

    def write(self, data):
        self.written += data

    async def drain(self):
        pass

    async def readexactly(self, n):
        if len(self.reply) < n:
            raise EOFError
        self.bytes_read += n
        data, self.reply = self.reply[:n], self.reply[n:]
        return data

    async def readline(self):
        raise AssertionError("an unbounded read lets a server fill the heap")

    def close(self):
        self.closed = True

    async def wait_closed(self):
        pass


@pytest.fixture
def board(monkeypatch, webhook):
    """The rest of the board a send touches: uasyncio, gc, ssl, the HMAC, the game and the schedule."""
    import asyncio

    state = types.SimpleNamespace(free=200000, stream=None, connections=[], game_active=False, now=0, halt=False, wifi=True)

    async def open_connection(host, port, ssl=None):
        state.connections.append((host, port, ssl is not None))
        return state.stream, state.stream

    async def sleep_ms(ms):
        state.now += ms
        if state.now > state.run_until:
            raise StopAsyncIteration

    state.run_until = 0
    uasyncio = types.ModuleType("uasyncio")
    uasyncio.open_connection = open_connection
    uasyncio.wait_for = asyncio.wait_for
    uasyncio.sleep_ms = sleep_ms
    monkeypatch.setitem(sys.modules, "uasyncio", uasyncio)

    gc = types.ModuleType("gc")
    gc.collect = lambda: None
    gc.mem_free = lambda: state.free
    monkeypatch.setitem(sys.modules, "gc", gc)

    backend = types.ModuleType("backend")
    backend.hmac_sha256 = lambda key, message: __import__("hmac").new(key, message, "sha256").digest()
    monkeypatch.setitem(sys.modules, "backend", backend)

    data_mapper = types.ModuleType("DataMapper")
    data_mapper.get_game_active = lambda: state.game_active
    monkeypatch.setitem(sys.modules, "DataMapper", data_mapper)

    phew = types.ModuleType("phew")
    phew.is_connected_to_wifi = lambda: state.wifi
    phew.server = types.ModuleType("phew.server")
    phew.server._halt_schedule = False
    monkeypatch.setitem(sys.modules, "phew", phew)
    monkeypatch.setitem(sys.modules, "phew.server", phew.server)

    import time

    monkeypatch.setattr(time, "ticks_ms", lambda: state.now, raising=False)
    monkeypatch.setattr(time, "ticks_add", lambda a, b: a + b, raising=False)
    monkeypatch.setattr(time, "ticks_diff", lambda a, b: a - b, raising=False)

    def run_for(ms):
        """Run the delivery task for ``ms`` of board time."""
        state.run_until = state.now + ms
        with pytest.raises(StopAsyncIteration):
            asyncio.run(webhook.run())

    state.run_for = run_for
    state.post = lambda body: asyncio.run(webhook._post(body))
    return state


def test_post_reads_only_the_status_code(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.stream = FakeStream(b"HTTP/1.1 204 No Content\r\n" + b"A" * 100000)

    assert board.post(b"{}") == 204
    assert board.stream.bytes_read == 12
    assert board.stream.closed
    assert board.connections == [("example.com", 443, True)]


def test_post_over_plain_http_skips_tls(webhook, board):
    import hashlib
    import hmac

    webhook.set_target("http://192.168.1.10:8080/hook", "s3cret")
    board.stream = FakeStream(b"HTTP/1.0 200 OK\r\n\r\n")

    assert board.post(b'{"a":1}') == 200
    assert board.connections == [("192.168.1.10", 8080, False)]
    assert b"Host: 192.168.1.10:8080\r\n" in board.stream.written
    signature = hmac.new(b"s3cret", b'{"a":1}', hashlib.sha256).hexdigest()
    assert b"X-Vector-Signature: " + signature.encode() in board.stream.written


@pytest.mark.parametrize("reply", [b"SSH-2.0-OpenSSH_9.6\r\n", b"HTTP/1.1 abc\r\n", b"HTTP"])
def test_post_refuses_a_reply_that_is_not_http(webhook, board, reply):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.stream = FakeStream(reply)

    with pytest.raises((ValueError, EOFError)):
        board.post(b"{}")
    assert board.stream.closed


@pytest.mark.parametrize("url,free,connects", [("https://example.com/hook", 63000, False), ("http://example.com/hook", 63000, True), ("http://example.com/hook", 15000, False)])
def test_post_does_not_start_without_enough_free_memory(webhook, board, url, free, connects):
    webhook.set_target(url, "s3cret")
    board.stream = FakeStream(b"HTTP/1.1 200 OK\r\n")
    board.free = free

    if connects:
        assert board.post(b"{}") == 200
    else:
        with pytest.raises(MemoryError):
            board.post(b"{}")
    assert bool(board.connections) == connects


def test_nothing_is_sent_while_a_game_is_active(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.stream = FakeStream(b"HTTP/1.1 200 OK\r\n" * 10)
    board.game_active = True
    webhook.send("fault", {"fault": "HDWR02"})

    board.run_for(60000)
    assert board.connections == []
    assert webhook.get_status() == {"url": "https://example.com/hook", "queued": 1, "in_game": True, "last_status": None, "last_error": None}

    # The game ends: still quiet for a few seconds, then the queue drains
    board.game_active = False
    board.run_for(webhook._QUIET_AFTER_GAME_MS - 2000)
    assert board.connections == []
    board.run_for(4000)
    assert len(board.connections) == 1
    assert webhook.get_status()["queued"] == 0


def test_switch_health_is_sent_a_short_while_after_a_game(webhook, board, monkeypatch):
    import json

    switches = types.ModuleType("Switches")
    switches.get_diagnostics = lambda: [{"row": 1, "col": 2, "val": 87, "label": "Left Sling"}, {"row": 3, "col": 4, "val": 100, "label": "Outhole"}]
    monkeypatch.setitem(sys.modules, "Switches", switches)
    webhook.set_target("https://example.com/hook", "s3cret")
    board.wifi = False

    # No game yet: no report
    board.run_for(120000)
    assert webhook._queue == []

    board.game_active = True
    board.run_for(5000)
    board.game_active = False
    board.run_for(webhook._SWITCH_HEALTH_DELAY_MS - 2000)
    assert webhook._queue == []
    board.run_for(4000)
    bodies = [json.loads(entry[0]) for entry in webhook._queue]
    assert [body["type"] for body in bodies] == ["switch_health"]
    assert bodies[0]["data"] == {"switches": [[1, 2, 87, "Left Sling"], [3, 4, 100, "Outhole"]]}

    # Once per game
    board.run_for(120000)
    assert len(webhook._queue) == 1


def test_adjustments_changed_is_sent_once_the_change_has_settled(webhook, board, monkeypatch):
    import json

    adjustments = types.ModuleType("Adjustments")
    adjustments.shadowRam = bytearray(64)
    adjustments._get_range_from_gamedef = lambda: (16, 48, 50)
    adjustments.get_active_adjustment = lambda: 1
    adjustments.get_names = lambda: ["Home", "Tournament", "", ""]
    monkeypatch.setitem(sys.modules, "Adjustments", adjustments)
    webhook.set_target("https://example.com/hook", "s3cret")
    board.wifi = False

    # What the board finds at boot is the baseline, not a change
    board.run_for(120000)
    assert webhook._queue == []

    # Outside the adjustment range: not a change
    adjustments.shadowRam[0] = 9
    board.run_for(120000)
    assert webhook._queue == []

    # The operator is still in the menu: each check sees a different value
    for value in range(1, 6):
        adjustments.shadowRam[20] = value
        board.run_for(webhook._ADJUSTMENTS_CHECK_MS)
    assert webhook._queue == []

    board.run_for(2 * webhook._ADJUSTMENTS_CHECK_MS)
    bodies = [json.loads(entry[0]) for entry in webhook._queue]
    assert [body["type"] for body in bodies] == ["adjustments_changed"]
    assert bodies[0]["data"] == {"profile": "Tournament"}

    board.run_for(120000)
    assert len(webhook._queue) == 1


def test_boards_without_adjustments_or_switches_send_neither(webhook, board, monkeypatch):
    adjustments = types.ModuleType("Adjustments")
    adjustments._get_range_from_gamedef = lambda: None
    monkeypatch.setitem(sys.modules, "Adjustments", adjustments)
    switches = types.ModuleType("Switches")
    switches.get_diagnostics = lambda: []
    monkeypatch.setitem(sys.modules, "Switches", switches)
    webhook.set_target("https://example.com/hook", "s3cret")
    board.wifi = False

    board.game_active = True
    board.run_for(5000)
    board.game_active = False
    board.run_for(180000)
    assert webhook._queue == []


@pytest.fixture
def system_config(monkeypatch):
    config = types.ModuleType("systemConfig")
    config.SystemVersion = "2.0.7"
    config.vectorSystem = "wpc"
    monkeypatch.setitem(sys.modules, "systemConfig", config)
    return config


def queued(webhook):
    import json

    return [(body["type"], body.get("data")) for body in (json.loads(entry[0]) for entry in webhook._queue)]


@pytest.mark.parametrize("found,reported", [("2.0.8", True), ("2.0.10", True), ("2.1.0", True), ("2.0.7", False), ("2.0.6", False), ("1.9.9", False), ("nightly", False), (None, False)])
def test_update_available_reports_only_a_newer_version(webhook, system_config, found, reported):
    webhook.set_target("https://example.com/hook", "s3cret")
    webhook.update_available(found)
    assert queued(webhook) == ([("update_available", {"version": "2.0.7", "available": found})] if reported else [])


def test_update_available_reports_each_version_once(webhook, system_config):
    webhook.set_target("https://example.com/hook", "s3cret")
    webhook.update_available("2.0.8")
    webhook.update_available("2.0.8")
    webhook.update_available("2.0.9")
    assert [data["available"] for _, data in queued(webhook)] == ["2.0.8", "2.0.9"]


def test_update_installed_is_reported_on_the_boot_after_an_update(webhook, system_config, tmp_path):
    webhook.set_target("https://example.com/hook", "s3cret")

    # A boot that did not follow an update
    webhook.report_update()
    assert queued(webhook) == []

    # The update notes the version it replaces, the new firmware boots and reports it once
    webhook.note_update()
    system_config.SystemVersion = "2.0.8"
    webhook.report_update()
    assert queued(webhook) == [("update_installed", {"version": "2.0.8", "previous": "2.0.7"})]
    assert list(tmp_path.iterdir()) == []
    webhook.report_update()
    assert len(webhook._queue) == 1


def test_an_update_leaves_nothing_behind_without_a_webhook(webhook, system_config, tmp_path):
    webhook.note_update()
    assert list(tmp_path.iterdir()) == []


def test_heartbeat_is_sent_once_a_day(webhook, board, monkeypatch):
    shared_state = types.ModuleType("SharedState")
    shared_state.faults = ["WIFI02: No Wifi Signal - weak"]
    shared_state.game_status = {}
    monkeypatch.setitem(sys.modules, "SharedState", shared_state)
    adjustments = types.ModuleType("Adjustments")
    adjustments._get_range_from_gamedef = lambda: None
    monkeypatch.setitem(sys.modules, "Adjustments", adjustments)
    switches = types.ModuleType("Switches")
    switches.get_diagnostics = lambda: []
    monkeypatch.setitem(sys.modules, "Switches", switches)
    webhook.set_target("https://example.com/hook", "s3cret")
    board.wifi = False
    board.free = 123456

    # One game on the first day
    board.game_active = True
    board.run_for(60000)
    board.game_active = False
    board.run_for(webhook._HEARTBEAT_S * 1000 - 120000)
    assert queued(webhook) == []

    board.run_for(120000)
    events = queued(webhook)
    assert [event for event, _ in events] == ["heartbeat"]
    data = events[0][1]
    assert abs(data.pop("uptime_s") - webhook._HEARTBEAT_S) <= 60
    assert data == {"free_memory": 123456, "wifi_rssi": None, "games": 1, "faults": ["WIFI02"]}

    board.run_for(webhook._HEARTBEAT_S * 1000)
    assert [event for event, _ in queued(webhook)] == ["heartbeat", "heartbeat"]
