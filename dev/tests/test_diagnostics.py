"""The Download logs report, run under CPython with the board modules stood in.

The heap map itself only exists on a board; here micropython.mem_info prints a
fake one through the same console mirror the board uses.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

COMMON = Path(__file__).resolve().parents[2] / "src" / "common"

LOG_START = 0x100
LOG_LENGTH = 0x1FFF
LOG_END = LOG_START + LOG_LENGTH - 16


def _stub(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    return module


class _FakeFram:
    def __init__(self):
        self.mem = bytearray(0x4000)
        self.reads = []

    def read(self, address, nbytes):
        self.reads.append(nbytes)
        return bytearray(self.mem[address : address + nbytes])

    def write(self, address, data):
        self.mem[address : address + len(data)] = data


class _WLAN:
    def __init__(self, iface):
        self.iface = iface

    def active(self):
        return self.iface == "sta"

    def status(self, param=None):
        if param == "rssi":
            return -61
        return 3

    def config(self, key):
        return {"ssid": "Arcade", "channel": 6, "pm": 0xA11142, "mac": b"\x28\xcd\xc1\x00\x01\x02"}[key]

    def ifconfig(self):
        return ("192.168.1.50", "255.255.255.0", "192.168.1.1", "192.168.1.1")


@pytest.fixture()
def board(monkeypatch, tmp_path):
    fram = _FakeFram()
    console = {"dupterm": None}

    def dupterm(stream, index=0):
        # MicroPython only takes a stream: io.IOBase subclasses or built in ones
        import io

        if stream is not None and not isinstance(stream, io.IOBase):
            raise TypeError("stream operation not supported")
        previous = console["dupterm"]
        console["dupterm"] = stream
        return previous

    def mem_info(verbose=0):
        # the real one prints the map one character per call
        text = "stack: 1000\nGC: total: 2048\n" + ("\n00000000: " + "h=====..TL" * 6 + "...." if verbose else "")
        for ch in text:
            if console["dupterm"] is not None:
                console["dupterm"].write(bytearray(ch.encode()))

    os_stub = types.ModuleType("os")
    for name in dir(__import__("os")):
        setattr(os_stub, name, getattr(__import__("os"), name))
    os_stub.dupterm = dupterm

    def ilistdir(top):
        import os as real_os

        for entry in real_os.scandir(top):
            yield (entry.name, 0x4000 if entry.is_dir() else 0x8000, 0)

    os_stub.ilistdir = ilistdir

    shared = _stub("SharedState", VectorVersion="9.9.9", faults=["WIFI02: No Wifi Signal - No wifi signal for ssid: Arcade"])
    stubs = {
        "SPI_Store": _stub("SPI_Store", read=fram.read, write=fram.write),
        "FramMap": _stub("FramMap", LOGGER_CONFIG={"AddressStart": LOG_START, "LoggerLength": LOG_LENGTH}),
        "SharedState": shared,
        "systemConfig": _stub("systemConfig", vectorSystem="wpc", SystemVersion="2.0.5"),
        "machine": _stub("machine", reset_cause=lambda: 1, PWRON_RESET=1, freq=lambda: 125000000),
        "network": _stub("network", STA_IF="sta", AP_IF="ap", WLAN=_WLAN, hostname=lambda: "WP-TZ"),
        "phew": _stub("phew", is_connected_to_wifi=lambda: True),
        "SPI_DataStore": _stub(
            "SPI_DataStore",
            read_record=lambda name, i: {"configuration": {"ssid": "Arcade"}, "extras": {"lastIP": "192.168.1.50!2"}}[name],
        ),
        "micropython": _stub("micropython", mem_info=mem_info, const=lambda value: value),
        "os": os_stub,
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(COMMON))
    for name in ("logger", "diagnostics", "wifi_health"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    # CPython's time has no ticks_ms
    import time

    monkeypatch.setattr(time, "ticks_ms", lambda: 1234, raising=False)
    import gc

    monkeypatch.setattr(gc, "mem_free", lambda: 150000, raising=False)
    monkeypatch.setattr(gc, "mem_alloc", lambda: 40000, raising=False)
    monkeypatch.setattr(gc, "threshold", lambda: -1, raising=False)
    logger = importlib.import_module("logger")
    diagnostics = importlib.import_module("diagnostics")
    files = tmp_path / "board"
    (files / "web" / "js").mkdir(parents=True)
    (files / "main.py").write_bytes(b"import backend\n")
    (files / "web" / "js" / "admin.js.gz").write_bytes(bytes(range(256)) * 300)
    monkeypatch.setattr(diagnostics, "_FILES_ROOT", str(files))
    return types.SimpleNamespace(files=files, fram=fram, logger=logger, diagnostics=diagnostics, console=console, shared=shared)


def _report(board):
    chunks = list(board.diagnostics.report_stream())
    return chunks, b"".join(chunks).decode()


def test_log_streams_in_large_chunks_oldest_first(board):
    log = board.logger.logger_instance
    log.NextWriteAddress = LOG_END - 5  # about to wrap
    log.log("first line")
    log.log("second line")
    board.fram.reads.clear()

    chunks = list(log.get_logs_stream(1024))

    assert b"".join(chunks).replace(b"\x00", b"").endswith(b"first line\nsecond line\n")
    assert len(b"".join(chunks)) == LOG_END - LOG_START
    assert max(len(c) for c in chunks) == 1024
    # the old stream yielded one byte per chunk, about 8000 of them
    assert len(chunks) < 12


def test_report_has_every_section(board):
    board.logger.logger_instance.log("hello from the log")
    chunks, text = _report(board)

    assert text.startswith("== Log ==\n")
    assert text.index("hello from the log") < text.index("== Board ==")
    assert text.index("== Files ==") < text.index("== Memory ==") < text.index("00000000: ")
    for heading in ("== Board ==", "== Faults ==", "== WiFi ==", "== Memory ==", "== Files ==", "== End =="):
        assert heading in text
    assert "vector: 9.9.9" in text
    assert "system: wpc 2.0.5" in text
    assert "WIFI02: No Wifi Signal" in text
    assert "status: 3" in text
    assert "rssi: -61" in text
    assert "mac: 28cdc1000102" in text
    assert "lastIP: 192.168.1.50!2" in text
    assert "00000000: h=====..TL" in text
    assert "hello from the log" in text
    assert "\x00" not in text
    assert max(len(c) for c in chunks) <= 1024


def test_console_is_handed_back_after_the_map(board):
    import io

    sentinel = io.IOBase()
    board.console["dupterm"] = sentinel
    _report(board)
    assert board.console["dupterm"] is sentinel


def test_no_faults_and_a_failing_probe_do_not_break_the_report(board, monkeypatch):
    board.shared.faults = []

    def broken(_iface):
        raise OSError(5)

    monkeypatch.setattr(sys.modules["network"], "WLAN", broken)
    _, text = _report(board)
    assert "== Faults ==\n\n== WiFi ==" in text
    assert "== WiFi ==\nOSError(5)" in text
    assert "== End ==" in text


def test_console_copy_keeps_what_fits(board):
    console = board.diagnostics._Console(4)
    console.write(bytearray(b"ab"))
    console.write(bytearray(b"cde"))
    console.write(bytearray(b"f"))
    assert bytes(console.buf[: console.length]) == b"abcd"


def test_file_list_matches_update_file_checksums(board, tmp_path):
    from dev.build_update import make_file_line
    from dev.utilities import compare_board_files as cbf

    chunks, text = _report(board)
    section = text.split("== Files ==\n")[1].split("\n== ")[0]
    assert len(section.splitlines()) == 2
    assert max(len(c) for c in chunks) <= 1024

    log = tmp_path / "log.txt"
    log.write_text(text)
    lines = ['{"version":"x"}']
    for rel in ("main.py", "web/js/admin.js.gz"):
        lines.append(make_file_line(rel, (board.files / rel).read_bytes()))
    lines.append(make_file_line("gone.py", b"x = 1\n"))
    lines.append(make_file_line("remove_extra_files.py", b"pass\n", execute=True))
    lines.append('{"sha256":"0","signature":"0"}')
    update = tmp_path / "update.json"
    update.write_text("\n".join(lines) + "\n")

    result = cbf.compare(cbf.read_update(update), cbf.read_board(log))
    assert result["matches"] == ["main.py", "web/js/admin.js.gz"]
    assert result["missing"] == ["gone.py"]
    assert result["differs"] == []

    (board.files / "main.py").write_bytes(b"import backend  \n")
    log.write_text(_report(board)[1])
    result = cbf.compare(cbf.read_update(update), cbf.read_board(log))
    assert len(result["differs"]) == 1 and result["differs"][0].startswith("main.py:")
    assert cbf.main([str(update), str(log)]) == 1


def test_heap_map_skipped_where_the_copy_could_hang(board, monkeypatch):
    # MicroPython before 1.25
    monkeypatch.setattr(sys, "implementation", types.SimpleNamespace(version=(1, 24, 1)))
    _, text = _report(board)
    assert "map skipped (needs MicroPython 1.25)" in text
    assert board.console["dupterm"] is None
    assert "== End ==" in text


def test_heap_map_buffer_falls_back_to_the_minimum(board, monkeypatch):
    tried = []
    real = board.diagnostics._Console

    def console(size):
        tried.append(size)
        if size > 2048:
            raise MemoryError
        return real(size)

    monkeypatch.setattr(board.diagnostics, "_Console", console)
    _, text = _report(board)
    assert tried[-1] == 2048
    assert "GC: total: 2048" in text

    monkeypatch.setattr(board.diagnostics, "_Console", lambda size: (_ for _ in ()).throw(MemoryError))
    _, text = _report(board)
    assert "map skipped (no memory for buffer)" in text
    assert "== End ==" in text


def test_a_large_file_gives_the_event_loop_turns_while_it_is_hashed(board):
    # the 76 KB file is hashed 4 KB at a time, with an empty chunk between
    chunks, text = _report(board)
    files = chunks[chunks.index(b"\n== Files ==\n") + 1 :]
    turns = 0
    for chunk in files:
        if chunk:
            break
        turns += 1
    assert turns >= 76800 // 4096
    assert "web/js/admin.js.gz 76800 " in text
