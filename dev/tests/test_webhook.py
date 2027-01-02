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
def board(monkeypatch):
    """The parts of the board webhook.py touches: the clock, the scheduler, the network, the game and free memory."""
    import asyncio

    state = types.SimpleNamespace(now=0, tasks=[], free=200000, stream=None, reply=None, connections=[], game_active=False, wifi=True)

    def schedule(func, phase_ms, frequency_ms=None, log=None):
        state.tasks.append([func, state.now + phase_ms, frequency_ms])

    def unschedule(func):
        state.tasks[:] = [task for task in state.tasks if task[0] != func]

    def run_for(ms):
        """Let ``ms`` of board time pass, running each scheduled task when it comes due."""
        end = state.now + ms
        while True:
            due = [task for task in state.tasks if task[1] <= end]
            if not due:
                break
            task = min(due, key=lambda task: task[1])
            state.now = max(state.now, task[1])
            if task[2] is None:
                state.tasks.remove(task)
            else:
                task[1] += task[2]
            task[0]()
        state.now = end

    async def open_connection(host, port, ssl=None):
        state.connections.append((host, port, ssl is not None))
        # ``reply`` is what every new connection answers; a test can also hand over one stream to inspect
        if state.reply is not None:
            state.stream = FakeStream(state.reply)
        return state.stream, state.stream

    state.schedule = schedule
    state.unschedule = unschedule
    state.run_for = run_for
    state.scheduled = lambda: sorted(task[0].__name__ for task in state.tasks)

    phew = types.ModuleType("phew")
    phew.is_connected_to_wifi = lambda: state.wifi
    phew.server = types.ModuleType("phew.server")
    phew.server.schedule = schedule
    phew.server.unschedule = unschedule
    monkeypatch.setitem(sys.modules, "phew", phew)
    monkeypatch.setitem(sys.modules, "phew.server", phew.server)

    uasyncio = types.ModuleType("uasyncio")
    uasyncio.open_connection = open_connection
    uasyncio.wait_for = asyncio.wait_for
    # A request started by the scheduler runs to its end at once
    uasyncio.create_task = lambda coroutine: asyncio.run(coroutine)
    monkeypatch.setitem(sys.modules, "uasyncio", uasyncio)

    gc = types.ModuleType("gc")
    gc.collect = lambda: None
    gc.mem_free = lambda: state.free
    monkeypatch.setitem(sys.modules, "gc", gc)

    backend = types.ModuleType("backend")
    backend.hmac_sha256 = lambda key, message: __import__("hmac").new(key, message, "sha256").digest()
    backend.unload_idle_code = lambda: state.unloads.append(True)
    state.unloads = []
    monkeypatch.setitem(sys.modules, "backend", backend)

    # MicroPython's SSLContext; CPython's refuses CERT_NONE while it checks hostnames
    tls = types.ModuleType("ssl")
    tls.PROTOCOL_TLS_CLIENT, tls.CERT_NONE = 0, 0
    tls.SSLContext = lambda protocol: types.SimpleNamespace(verify_mode=None)
    monkeypatch.setitem(sys.modules, "ssl", tls)

    discovery = types.ModuleType("discovery")
    discovery.move_devices_low = lambda: None
    monkeypatch.setitem(sys.modules, "discovery", discovery)

    data_mapper = types.ModuleType("DataMapper")
    data_mapper.get_game_active = lambda: state.game_active
    monkeypatch.setitem(sys.modules, "DataMapper", data_mapper)

    state.post = lambda module, body: asyncio.run(module._post(body))
    return state


@pytest.fixture
def webhook(monkeypatch, tmp_path, fram, board):
    """Import src/common/webhook.py under CPython with the MicroPython bits stubbed."""
    micropython = types.ModuleType("micropython")
    micropython.const = lambda value: value
    monkeypatch.setitem(sys.modules, "micropython", micropython)

    origin = types.ModuleType("origin")
    origin.get_machine_id = lambda: "deadbeef"
    monkeypatch.setitem(sys.modules, "origin", origin)
    gate = types.ModuleType("webhook_gate")
    gate._webhook_registered = None
    monkeypatch.setitem(sys.modules, "webhook_gate", gate)

    spi_store = types.ModuleType("SPI_Store")
    spi_store.read = lambda address, nbytes: bytes(fram[address : address + nbytes])
    spi_store.write = lambda address, data: fram.__setitem__(slice(address, address + len(data)), data)
    monkeypatch.setitem(sys.modules, "SPI_Store", spi_store)

    data_store = types.ModuleType("SPI_DataStore")
    data_store.memory_map = {"webhook": {"start": _RECORD_START, "size": 161, "count": 1}}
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


@pytest.fixture
def system_config(monkeypatch):
    config = types.ModuleType("systemConfig")
    config.SystemVersion = "2.0.7"
    config.vectorSystem = "wpc"
    monkeypatch.setitem(sys.modules, "systemConfig", config)
    return config


def queued(webhook):
    """The waiting events as (type, data) pairs."""
    import json

    return [(body["type"], body.get("data")) for body in (json.loads(entry[0]) for entry in webhook._queue)]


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


def test_parse_url_defaults_port_and_path(webhook):
    assert webhook.parse_url("https://example.com") == (True, "example.com", 443, "/")
    assert webhook.parse_url("https://example.com:8443/hooks/vector?x=1") == (True, "example.com", 8443, "/hooks/vector?x=1")
    assert webhook.parse_url("http://example.com") == (False, "example.com", 80, "/")
    assert webhook.parse_url("http://192.168.1.10:8080/hook") == (False, "192.168.1.10", 8080, "/hook")


@pytest.mark.parametrize("url", ["ftp://example.com/hook", "https:///hook", "http:///hook", "example.com"])
def test_parse_url_rejects_other_schemes_and_empty_hosts(webhook, url):
    with pytest.raises(ValueError):
        webhook.parse_url(url)


def test_record_fits_its_fram_slot(webhook):
    from struct import calcsize

    assert calcsize(webhook._RECORD_FORMAT) == 161


def test_send_does_nothing_without_a_target(webhook, board):
    webhook.send("reset")
    assert webhook.get_status()["queued"] == 0
    assert board.tasks == []


@pytest.mark.parametrize("fill", [0x00, 0xFF])
def test_fram_that_never_held_a_webhook_reads_as_none(webhook, fram, fill):
    fram[:] = bytes([fill]) * len(fram)
    assert webhook.get_status()["url"] is None


def test_too_long_url_or_secret_is_refused(webhook):
    with pytest.raises(ValueError):
        webhook.set_target("https://" + "a" * (webhook.MAX_URL_LENGTH + 1), "s3cret")
    with pytest.raises(ValueError):
        webhook.set_target("https://example.com/hook", "s" * (webhook.MAX_SECRET_LENGTH + 1))
    assert webhook.get_status()["url"] is None


@pytest.mark.parametrize("scheme", ["https://", "http://"])
def test_longest_url_and_secret_round_trip(webhook, scheme):
    # The scheme is kept in the marker byte, so it does not count against the URL
    url = scheme + "example.com/" + "a" * (webhook.MAX_URL_LENGTH - len("example.com/"))
    webhook.set_target(url, "s" * webhook.MAX_SECRET_LENGTH)

    webhook._target = False
    assert webhook.get_status()["url"] == url
    assert webhook._target[1] == b"s" * webhook.MAX_SECRET_LENGTH


def test_a_typical_discord_webhook_url_fits(webhook):
    url = "https://discord.com/api/webhooks/1234567890123456789/" + "t" * 68
    webhook.set_target(url, "s3cret")
    webhook._target = False
    assert webhook.get_status()["url"] == url


def test_target_survives_a_fresh_import_and_clear_forgets_it(webhook):
    import webhook_gate

    webhook.set_target("https://example.com/hook", "s3cret")
    assert webhook_gate._webhook_registered is True

    webhook._target = False
    assert webhook.get_status()["url"] == "https://example.com/hook"
    assert "s3cret" not in str(webhook.get_status())

    webhook.clear_target()
    assert webhook_gate._webhook_registered is False
    webhook._target = False
    assert webhook.get_status()["url"] is None


def test_registering_schedules_the_timed_events_and_clearing_removes_them(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    webhook.set_target("https://example.com/other", "s3cret")
    assert board.scheduled() == ["check_adjustments", "heartbeat"]

    webhook.clear_target()
    assert board.scheduled() == []


def test_booted_queues_a_reset(webhook):
    webhook.set_target("http://example.com/hook", "s3cret")
    webhook.booted()
    assert "reset" in [kind for kind, _ in queued(webhook)]


def test_a_setting_is_reported_only_when_it_changes(webhook):
    webhook.set_target("http://example.com/hook", "s3cret")
    webhook.setting_changed("tournament_mode", True, True)
    assert queued(webhook) == []
    webhook.setting_changed("tournament_mode", False, True)
    assert queued(webhook) == [("settings_changed", {"setting": "tournament_mode", "value": True})]


def test_release_memory_empties_the_queue(webhook):
    webhook.set_target("https://example.com/hook", "s3cret")
    webhook.send("reset")
    webhook.release_memory()
    assert webhook.get_status()["queued"] == 0


def test_send_numbers_messages_and_drops_the_oldest_when_full(webhook):
    import json

    webhook.set_target("https://example.com/hook", "s3cret")
    for i in range(8):
        webhook.send("end_of_game", {"game_num": i})

    bodies = [json.loads(entry[0]) for entry in webhook._queue]
    assert len(bodies) == 6
    assert bodies[0]["n"] == 3
    boot = bodies[-1].pop("boot")
    assert len(boot) == 8 and all(body.get("boot", boot) == boot for body in bodies)
    assert bodies[-1] == {"machine_id": "deadbeef", "type": "end_of_game", "n": 8, "data": {"game_num": 7}}


def test_post_reads_only_the_status_code(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.stream = FakeStream(b"HTTP/1.1 204 No Content\r\n" + b"A" * 100000)

    assert board.post(webhook, b"{}") == 204
    assert board.stream.bytes_read == 12
    assert board.stream.closed
    assert board.connections == [("example.com", 443, True)]


def test_post_over_plain_http_skips_tls(webhook, board):
    import hashlib
    import hmac

    webhook.set_target("http://192.168.1.10:8080/hook", "s3cret")
    board.stream = FakeStream(b"HTTP/1.0 200 OK\r\n\r\n")

    assert board.post(webhook, b'{"a":1}') == 200
    assert board.connections == [("192.168.1.10", 8080, False)]
    assert b"Host: 192.168.1.10:8080\r\n" in board.stream.written
    signature = hmac.new(b"s3cret", b'{"a":1}', hashlib.sha256).hexdigest()
    assert b"X-Vector-Signature: " + signature.encode() in board.stream.written


@pytest.mark.parametrize("reply", [b"SSH-2.0-OpenSSH_9.6\r\n", b"HTTP/1.1 abc\r\n", b"HTTP"])
def test_post_refuses_a_reply_that_is_not_http(webhook, board, reply):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.stream = FakeStream(reply)

    with pytest.raises((ValueError, EOFError)):
        board.post(webhook, b"{}")
    assert board.stream.closed


@pytest.mark.parametrize(
    "url,free,connects", [("https://example.com/hook", 33000, False), ("https://example.com/hook", 35000, True), ("http://example.com/hook", 33000, True), ("http://example.com/hook", 15000, False)]
)
def test_post_does_not_start_without_enough_free_memory(webhook, board, url, free, connects):
    webhook.set_target(url, "s3cret")
    board.stream = FakeStream(b"HTTP/1.1 200 OK\r\n")
    board.free = free

    if connects:
        assert board.post(webhook, b"{}") == 200
    else:
        with pytest.raises(MemoryError):
            board.post(webhook, b"{}")
    assert bool(board.connections) == connects


def test_an_event_is_delivered_by_the_scheduler_and_then_nothing_is_left_running(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.reply = b"HTTP/1.1 200 OK\r\n"
    webhook.send("fault", {"fault": "HDWR02"})
    webhook.send("reset")
    assert board.scheduled() == ["check_adjustments", "deliver", "heartbeat"]

    board.run_for(9000)
    assert board.connections == []
    board.run_for(2000)
    assert len(board.connections) == 2
    assert webhook.get_status() == {"url": "https://example.com/hook", "queued": 0, "last_status": 200, "last_error": None}
    # Only the two timed events stay on the scheduler: nothing polls the empty queue
    assert board.scheduled() == ["check_adjustments", "heartbeat"]


def test_a_failed_send_is_retried_once_then_dropped(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.reply = b"HTTP/1.1 500 Oops\r\n"
    webhook.send("reset")

    board.run_for(11000)
    assert len(board.connections) == 1 and webhook.get_status()["queued"] == 1
    board.run_for(20000)
    assert len(board.connections) == 1
    board.run_for(11000)
    assert len(board.connections) == 2
    assert webhook.get_status() == {"url": "https://example.com/hook", "queued": 0, "last_status": 500, "last_error": None}
    assert "deliver" not in board.scheduled()


@pytest.mark.parametrize("url", ["https://example.com/hook", "http://example.com/hook"])
def test_only_an_https_send_unloads_the_idle_modules(webhook, board, url):
    webhook.set_target(url, "s3cret")
    board.reply = b"HTTP/1.1 200 OK\r\n"
    webhook.send("reset")
    board.run_for(11000)
    assert len(board.connections) == 1
    assert bool(board.unloads) == url.startswith("https")


def test_a_send_without_the_memory_is_tried_again_soon_and_given_up_after_ten_times(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.free = 20000
    webhook.send("reset")
    board.run_for(10000 + 8 * 5000 + 1000)
    assert webhook.get_status()["queued"] == 1
    assert webhook.get_status()["last_error"] == "not enough free memory to send"
    board.run_for(5000)
    assert webhook.get_status()["queued"] == 0
    assert board.connections == []


def test_an_unreachable_server_is_reported_in_the_status(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.free = 1000
    webhook.send("reset")

    board.run_for(11000)
    assert webhook.get_status()["last_error"] == "not enough free memory to send"
    assert webhook.get_status()["last_status"] is None


def test_delivery_waits_for_the_game_and_for_wifi(webhook, board):
    webhook.set_target("https://example.com/hook", "s3cret")
    board.reply = b"HTTP/1.1 200 OK\r\n"
    board.game_active = True
    webhook.send("fault", {"fault": "HDWR02"})

    board.run_for(120000)
    assert board.connections == []
    assert webhook.get_status()["queued"] == 1

    board.game_active = False
    board.wifi = False
    board.run_for(60000)
    assert board.connections == []

    board.wifi = True
    board.run_for(11000)
    assert len(board.connections) == 1
    assert webhook.get_status()["queued"] == 0


def test_a_game_ending_reports_the_game_and_then_the_switch_health(webhook, board, monkeypatch):
    switches = types.ModuleType("Switches")
    switches.get_diagnostics = lambda: [{"row": 1, "col": 2, "val": 87, "label": "Left Sling"}, {"row": 3, "col": 4, "val": 100, "label": "Outhole"}]
    monkeypatch.setitem(sys.modules, "Switches", switches)
    webhook.set_target("https://example.com/hook", "s3cret")
    board.wifi = False

    webhook.game_ended(42, 2)
    assert queued(webhook) == [("end_of_game", {"game_num": 42, "players": 2})]

    board.run_for(29000)
    assert len(webhook._queue) == 1
    board.run_for(2000)
    assert queued(webhook)[1] == ("switch_health", {"switches": [[1, 2, 87, "Left Sling"], [3, 4, 100, "Outhole"]]})

    # Once per game
    board.run_for(120000)
    assert len(webhook._queue) == 2


def test_adjustments_changed_is_sent_when_the_adjustments_differ_from_the_last_look(webhook, board, monkeypatch):
    adjustments = types.ModuleType("Adjustments")
    adjustments.shadowRam = bytearray(64)
    adjustments._get_range_from_gamedef = lambda: (16, 48, 50)
    adjustments.get_adjustments_status = lambda: {"adjustments_support": True, "profiles": [("Home", False, True), ("Tournament", True, True), ("", False, False), ("", False, False)]}
    monkeypatch.setitem(sys.modules, "Adjustments", adjustments)
    webhook.set_target("https://example.com/hook", "s3cret")
    board.wifi = False

    # What the board finds at boot is the baseline, not a change
    board.run_for(600000)
    assert queued(webhook) == []

    # Outside the adjustment range: not a change
    adjustments.shadowRam[0] = 9
    board.run_for(600000)
    assert queued(webhook) == []

    # Not looked at while a game is on
    adjustments.shadowRam[20] = 1
    board.game_active = True
    board.run_for(600000)
    assert queued(webhook) == []

    board.game_active = False
    board.run_for(300000)
    assert queued(webhook) == [("adjustments_changed", {"profile": "Tournament"})]

    board.run_for(600000)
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

    webhook.game_ended(1, 1)
    board.run_for(900000)
    assert [event for event, _ in queued(webhook)] == ["end_of_game"]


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
    webhook.update_installed()
    assert queued(webhook) == []

    # The update notes the version it replaces, the new firmware boots and reports it once
    webhook.update_installed(rebooting=True)
    system_config.SystemVersion = "2.0.8"
    webhook.update_installed()
    assert queued(webhook) == [("update_installed", {"version": "2.0.8", "previous": "2.0.7"})]
    assert list(tmp_path.iterdir()) == []
    webhook.update_installed()
    assert len(webhook._queue) == 1


def test_an_update_leaves_nothing_behind_without_a_webhook(webhook, system_config, tmp_path):
    webhook.update_installed(rebooting=True)
    assert list(tmp_path.iterdir()) == []


def test_heartbeat_is_sent_once_a_day(webhook, board, monkeypatch):
    shared_state = types.ModuleType("SharedState")
    shared_state.faults = ["WIFI02: No Wifi Signal - weak"]
    shared_state.game_status = {}
    monkeypatch.setitem(sys.modules, "SharedState", shared_state)
    adjustments = types.ModuleType("Adjustments")
    adjustments._get_range_from_gamedef = lambda: None
    monkeypatch.setitem(sys.modules, "Adjustments", adjustments)
    webhook.set_target("https://example.com/hook", "s3cret")
    board.wifi = False
    board.free = 123456
    webhook._games = 3

    board.run_for(86400000 - 1000)
    assert queued(webhook) == []

    board.run_for(1000)
    assert queued(webhook) == [("heartbeat", {"uptime_days": 1, "free_memory": 123456, "wifi_rssi": None, "games": 3, "faults": ["WIFI02"]})]

    board.run_for(86400000)
    assert [data["uptime_days"] for _, data in queued(webhook)] == [1, 2]


DATA_STORES = sorted(Path(COMMON_SRC).parent.glob("*/SPI_DataStore.py"))


@pytest.mark.parametrize("path", DATA_STORES, ids=lambda path: path.parent.name)
def test_every_system_has_a_webhook_record_that_overlaps_nothing(webhook, monkeypatch, path):
    """Systems with their own SPI_DataStore.py each need the record: without it, registering a webhook is a 500."""
    import importlib.util
    from struct import calcsize

    logger = types.ModuleType("logger")
    logger.logger_instance = None
    monkeypatch.setitem(sys.modules, "logger", logger)
    spec = importlib.util.spec_from_file_location("data_store_under_test", path)
    data_store = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(data_store)

    record = data_store.memory_map["webhook"]
    assert record["size"] == calcsize(webhook._RECORD_FORMAT)

    # The logger, the highest of the fixed regions, ends at 0x45FF
    previous_end = 0x45FF
    for start, name, entry in sorted((entry["start"], name, entry) for name, entry in data_store.memory_map.items()):
        assert start > previous_end, name
        previous_end = start + entry["size"] * entry["count"] * entry.get("sets", 1) - 1

    # show_mem_map works the addresses out again, and must agree
    data_store.show_mem_map()
    assert data_store.memory_map["webhook"]["start"] + 161 == min(entry["start"] for name, entry in data_store.memory_map.items() if name != "webhook")

    # Registering goes through this system's own map
    monkeypatch.setattr(sys.modules["SPI_DataStore"], "memory_map", data_store.memory_map)
    stored = bytearray(0x8000)
    monkeypatch.setattr(sys.modules["SPI_Store"], "read", lambda address, nbytes: bytes(stored[address : address + nbytes]))
    monkeypatch.setattr(sys.modules["SPI_Store"], "write", lambda address, data: stored.__setitem__(slice(address, address + len(data)), data))
    webhook.set_target("http://192.168.16.162:8477/hook", "s3cret")
    webhook._target = False
    assert webhook.get_status()["url"] == "http://192.168.16.162:8477/hook"


def game_configs(system):
    """The (file name, config) of every game a system supports."""
    import json

    def numbers(value):
        """Some configs write addresses as "0x7A2"; GameDefsLoad turns those into numbers."""
        if isinstance(value, dict):
            return {key: numbers(item) for key, item in value.items()}
        return int(value, 16) if isinstance(value, str) and value.startswith("0x") else value

    folder = Path(COMMON_SRC).parent / system / "config"
    return [(path.name, numbers(json.loads(path.read_text(encoding="utf-8-sig")))) for path in sorted(folder.glob("*.json"))]


@pytest.fixture
def machine(webhook, monkeypatch):
    """Load a system's own modules from src/, over a blank shadow RAM and a blank FRAM."""
    import builtins

    ram = bytearray(0x2000)
    stored = bytearray(0x8000)

    def load(system, name):
        monkeypatch.setattr(builtins, "const", lambda value: value, raising=False)
        logger = types.ModuleType("logger")
        logger.logger_instance = types.SimpleNamespace(log=lambda message: None)
        shadow = types.ModuleType("Shadow_Ram_Definitions")
        shadow.shadowRam = ram
        shared = types.ModuleType("SharedState")
        shared.gdata = {}
        store = types.ModuleType("SPI_Store")
        store.read = lambda address, nbytes: bytes(stored[address : address + nbytes])
        store.write = lambda address, data: stored.__setitem__(slice(address, address + len(data)), data)
        for stub in (logger, shadow, shared, store, types.ModuleType("displayMessage"), types.ModuleType("faults")):
            monkeypatch.setitem(sys.modules, stub.__name__, stub)
        # The stubs above stay; the system's other modules come from its folder, then from common
        monkeypatch.syspath_prepend(str(Path(COMMON_SRC).parent / system))
        for module in ("FramMap", "DataMapper", "Adjustments"):
            monkeypatch.delitem(sys.modules, module, raising=False)
        return __import__(name), shared

    yield types.SimpleNamespace(load=load, ram=ram)
    for module in ("FramMap", "DataMapper", "Adjustments"):
        sys.modules.pop(module, None)


@pytest.mark.parametrize("system", ["sys11", "wpc", "data_east", "classic", "whitestar", "em"])
def test_adjustments_changed_works_with_every_systems_games(webhook, machine, monkeypatch, system):
    """Each system has its own Adjustments module: change one byte at each end of each adjustment block."""
    _, shared = machine.load(system, "Adjustments")
    webhook.set_target("https://example.com/hook", "s3cret")
    monkeypatch.setattr(webhook, "_game_active", lambda: False)
    supported = 0
    for name, config in game_configs(system):
        shared.gdata = {"Adjustments": {"Type": 0}, **config}
        adjustments = config.get("Adjustments", {})
        addresses = [adjustments[key] for key in adjustments if key.endswith("StartAdr") or key.endswith("EndAdr")]
        if not adjustments.get("Type") or not adjustments.get("ChecksumStartAdr"):
            addresses = []
        supported += bool(addresses)

        reported = [None]
        webhook.check_adjustments(reported)
        assert queued(webhook) == [], name
        for address in addresses:
            if not address:
                continue
            machine.ram[address] ^= 0x01
            webhook.check_adjustments(reported)
            assert [event for event, _ in queued(webhook)] == ["adjustments_changed"], (name, address)
            webhook._queue.clear()
            webhook.check_adjustments(reported)
            assert queued(webhook) == [], name
    assert bool(supported) == (system not in ("classic", "em"))


@pytest.mark.parametrize("system", ["sys11", "wpc", "data_east", "classic", "whitestar"])
def test_no_game_reads_as_active_on_an_idle_machine(webhook, machine, monkeypatch, system):
    """A game stuck on "active" would hold every event back for good."""
    _, shared = machine.load(system, "DataMapper")
    for name, config in game_configs(system):
        shared.gdata = config
        in_play = config.get("InPlay", {})
        if "GameActiveValue" in in_play:
            # WPC names the value that means "playing", which can be 0: idle is any other
            machine.ram[in_play["GameActiveAdr"]] = in_play["GameActiveValue"] ^ 0xFF
        assert webhook._game_active() is False, name
