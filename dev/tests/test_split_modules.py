"""dev/split_modules.py: a split module has to behave like the one file it came from."""

import ast
import contextlib
import importlib
import json
import re
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from dev import split_modules
from dev.split_modules import BLOCK, SPLIT, SplitError, compiled_size, names_used_elsewhere, split_source

ROOT = Path(__file__).resolve().parents[2]
BACKEND = (ROOT / "src/common/backend.py").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def backend_split():
    """(files, parts, stand-ins) of the real backend.py"""
    return split_source("backend", BACKEND, names_used_elsewhere(ROOT / "src", "backend"), **SPLIT["backend.py"])


@contextlib.contextmanager
def firmware(folder, extra_modules=()):
    """Import what is in `folder`, with on_demand.py and a clock the test sets."""
    clock = types.ModuleType("time")
    clock.now = 100000
    clock.ticks_ms = lambda: clock.now
    clock.ticks_diff = lambda a, b: a - b
    clock.time = lambda: clock.now // 1000
    clock.sleep = lambda seconds: None
    micropython = types.ModuleType("micropython")
    micropython.const = lambda value: value
    memory = types.ModuleType("gc")
    memory.collect = memory.threshold = lambda *args: None
    memory.mem_free = lambda: 50000
    before, path = dict(sys.modules), list(sys.path)
    sys.modules.update({"time": clock, "micropython": micropython, "gc": memory}, **dict(extra_modules))
    sys.modules.pop("on_demand", None)
    sys.path[:0] = [str(folder), str(ROOT / "src/common")]
    importlib.invalidate_caches()
    write_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        yield clock
    finally:
        sys.dont_write_bytecode = write_bytecode
        sys.path[:] = path
        for name in set(sys.modules) - set(before):
            del sys.modules[name]
        sys.modules.update(before)


def write(folder, files):
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")


SMALL = '''
from binascii import hexlify
from micropython import const

_HOUR = const(60 * 60)
_DAY = const(24 * _HOUR)
count = 0
seen = {}
name = "module"


def bump(by=1):
    """Sets a module variable."""
    global count
    count += by
    return count


def day():
    return _DAY


def shadow(name):
    seen = [name for name in (name, name)]
    return seen + [hexlify(b"a").decode()]


def nested():
    def inner():
        global count
        count = 50
        return name
    return inner() + str([count for _ in range(2)])


def remember(key):
    seen[key] = day()
    return len(seen)


def stream():
    yield bump()
    yield name


def keeps_state(state=[0]):
    state[0] += 1
    return state[0]


def stays():
    return day() + bump(0)
'''


def test_functions_behave_the_same_after_a_split(tmp_path, monkeypatch):
    monkeypatch.setattr(split_modules, "BLOCK", 400 + split_modules.PATH_ALLOWANCE)  # several parts, so they call each other
    names = {"bump", "day", "shadow", "nested", "remember", "stream"}
    files, parts, stand_ins = split_source("small", SMALL, names, keep=("stays",))
    assert len(parts) > 1 and sorted(sum(parts, [])) == sorted(names) == stand_ins
    write(tmp_path, files)
    with firmware(tmp_path):
        small = importlib.import_module("small")
        assert [small.bump(), small.bump(by=5), small.count] == [1, 6, 6]
        assert small.day() == 86400
        assert small.shadow("x") == ["x", "x", "61"]
        assert small.nested() == "module[50, 50]" and small.count == 50
        assert small.remember("a") == 1 and small.seen == {"a": 86400}
        assert list(small.stream()) == [51, "module"]
        assert [small.keeps_state(), small.keeps_state()] == [1, 2]
        assert small.stays() == 86451


def test_at_most_two_parts_stay_loaded_and_idle_ones_go(tmp_path, monkeypatch):
    monkeypatch.setattr(split_modules, "BLOCK", split_modules.PATH_ALLOWANCE)  # one function to a part
    files, parts, _ = split_source("small", SMALL, {"bump", "day", "shadow"}, keep=("stays",))
    write(tmp_path, files)
    with firmware(tmp_path) as clock:
        small = importlib.import_module("small")
        on_demand = sys.modules["on_demand"]
        small.bump(), small.day(), small.shadow("x")
        assert [entry[0] for entry in on_demand._loaded] == ["small_2", "small_3"]
        assert not [name for name in sys.modules if name.startswith("small_")]
        clock.now += 10000
        small.day()
        clock.now += 10000
        on_demand.drop_idle()
        assert [entry[0] for entry in on_demand._loaded] == ["small_2"]
        on_demand.unload()
        assert on_demand._loaded == []


def test_a_part_from_another_version_is_refused(tmp_path):
    files, _, _ = split_source("small", SMALL, {"day"}, keep=("stays",))
    other, _, _ = split_source("small", SMALL + "\n", {"day"}, keep=("stays",))
    write(tmp_path, dict(files, **{"small_1.py": other["small_1.py"]}))
    with firmware(tmp_path):
        with pytest.raises(ImportError, match="another version"):
            importlib.import_module("small").day()


@pytest.mark.parametrize("line", ["    return missing_name", "    class Inside:\n        pass"])
def test_code_it_cannot_split_stops_the_build(line):
    with pytest.raises(SplitError):
        split_source("small", f"def broken():\n{line}\n")


def test_a_name_in_the_lists_has_to_exist():
    with pytest.raises(SplitError, match="gone"):
        split_source("small", SMALL, keep=("gone",))


def test_backend_parts_fit_a_flash_block(backend_split):
    files, parts, _ = backend_split
    assert len(files) == len(parts) + 1
    for name, text in files.items():
        if name != "backend.py":
            assert compiled_size(text) <= BLOCK


def test_everything_an_open_page_polls_is_in_one_part(backend_split):
    _, parts, _ = backend_split
    assert set(SPLIT["backend.py"]["first"]) <= set(parts[0])


def test_what_an_update_needs_stays_loaded(backend_split):
    """The parts on flash are replaced while the old firmware runs."""
    files, _, _ = backend_split
    for path in ("/api/auth/challenge", "/api/version", "/api/update/check", "/api/update/apply", "/api/settings/reboot"):
        assert f"@add_route('{path}'" in files["backend.py"]


class Request:
    is_usb_transport, method, protocol = True, "USB", "USB"
    client_ip, raw_data, headers = "10.0.0.5", None, {}

    def __init__(self, path, data):
        self.path, self.data = path, data


# enough for most routes to get past checking their input; the others answer with their error
DATA = {
    "enable": True, "ip": "10.0.0.9", "secret": "s", "address": 4, "offset": 4, "count": 2, "length": 2, "value": 1, "values": [1, 2], "data": [1],
    "on-machine": True, "web-ui": True, "tournament_mode": True, "show_ip": True, "always": True, "enabled": False, "index": 1, "name": "N",
    "id": 1, "initials": "ABC", "full_name": "A B", "score": 5, "player_index": 1, "list": "leaders", "format_id": 0, "date": [2026, 1, 2, 3, 4, 5],
    "delete": [{"initials": "ABC", "score": 5}],
}  # fmt: skip


def plain(value):
    return re.sub(r"id='\d+'|0x[0-9a-fA-F]+", "", repr(value))


class Record(dict):
    """A stored record with a plausible value for any field."""

    def __missing__(self, key):
        return {"initials": "ABC", "full_name": "A B", "ssid": "net", "password": "p", "Gpassword": "p", "gamename": "G", "count": 2}.get(key, 5)

    def get(self, key, default=None):
        return self[key]


def answers(folder):
    """What every route answers, and every call it makes into the rest of the firmware."""
    board = MagicMock(name="board")
    stubs = {}
    names = {p.stem for p in (ROOT / "src").rglob("*.py")} | {"uctypes", "machine", "network", "urandom", "ntptime", "uasyncio", "phew", "phew.server", "phew.ntp"}
    for name in names - {"backend", "on_demand", "secrets"}:
        if name not in sys.stdlib_module_names:
            stubs[name] = getattr(board, name.replace(".", "_"))
    board.systemConfig.vectorSystem = "none"
    board.systemConfig.SystemVersion = "1.2.3"
    board.urandom.getrandbits.return_value = 5
    board.Shadow_Ram_Definitions.SRAM_DATA_BASE = 0
    board.Shadow_Ram_Definitions.SRAM_DATA_LENGTH = 16
    board.ls.ls.return_value = []
    board.SPI_DataStore.read_record.side_effect = lambda *args: Record()
    board.SPI_DataStore.memory_map = {name: Record() for name in ("leaders", "tournament", "names", "individual", "extras", "configuration")}
    board.SharedState.gdata = {"GameInfo": {"GameName": "G", "System": "9"}}
    board.SharedState.faults = []
    board.scanwifi.scan_wifi2.side_effect = lambda: [{"ssid": "net", "rssi": -40, "configured": False}]
    board.SPI_DataStore.readIP.return_value = "10.0.0.2"
    stubs["ujson"] = types.ModuleType("ujson")
    stubs["ujson"].loads = json.loads
    stubs["ujson"].dumps = lambda value: json.dumps(value, default=lambda fake: "fake")
    routes = {}
    board.phew_server.add_route.side_effect = routes.__setitem__
    results = {}
    with firmware(folder, stubs) as clock:
        backend = importlib.import_module("backend")
        on_demand = importlib.import_module("on_demand")
        backend.add_ap_mode_routes()
        paths = re.findall(r'@add_route\("([^"]+)"', BACKEND)
        for path in paths:
            for data in ({}, dict(DATA)):
                board.reset_mock()
                clock.now += 100000  # past any cool down or login lockout
                handler = routes.get(path) or on_demand.find_route(path)
                assert handler, f"no handler for {path}"
                response = handler(Request(path, data))
                if isinstance(response, types.GeneratorType):
                    response = list(response)
                elif isinstance(response, tuple) and isinstance(response[0], types.GeneratorType):
                    response = (list(response[0]),) + response[1:]
                results[path, len(data)] = plain(response), plain([c for c in board.mock_calls if "add_route" not in c[0]])
        assert on_demand.find_route("/api/no/such/route") is None
        assert on_demand.find_route("/") is None
    return results


def test_every_backend_route_answers_the_same(tmp_path, backend_split):
    whole, split = tmp_path / "whole", tmp_path / "split"
    whole.mkdir(), split.mkdir()
    write(whole, {"backend.py": BACKEND})
    write(split, backend_split[0])
    before, after = answers(whole), answers(split)
    assert len(before) > 100
    assert before == after
    # the comparison is worth little if most routes only fail: these ran to their last line
    # ("Invalid response type" is the fake board's own object, handed on as the answer)
    worked = {path for (path, _), (response, _) in before.items() if ", 200, " in response or response.startswith("[") or "Invalid response type" in response}
    assert len(worked) > 50


def test_cool_down_survives_a_part_being_dropped(tmp_path, backend_split):
    write(tmp_path, backend_split[0])
    tree = ast.parse(backend_split[0]["backend.py"])
    cool_down = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "cool_down")
    space = {"_last_calls": {}, "json_dumps": json.dumps, "time": lambda: 1000}
    exec(compile(ast.Module(body=[cool_down], type_ignores=[]), "backend.py", "exec"), space)

    def logs(request):
        return "ok"

    assert space["cool_down"](10, True)(logs)(None) == "ok"
    assert space["cool_down"](10, True)(logs)(None)[1] == 429
    space["time"] = lambda: 1011
    assert space["cool_down"](10, True)(logs)(None) == "ok"
