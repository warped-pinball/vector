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
        "micropython": _stub("micropython", mem_info=mem_info),
        "os": os_stub,
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(COMMON))
    for name in ("logger", "diagnostics"):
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

    assert text.startswith("== Log (oldest first) ==\n")
    assert text.index("hello from the log") < text.index("== Board ==")
    for heading in ("== Board ==", "== Faults ==", "== WiFi ==", "== Memory ==", "== Heap block map ==", "== Log (oldest first) ==", "== End =="):
        assert heading in text
    assert "Vector version: 9.9.9" in text
    assert "System: wpc 2.0.5" in text
    assert "WIFI02: No Wifi Signal" in text
    assert "Link status: 3 (connected with an IP address)" in text
    assert "Signal (RSSI, dBm): -61" in text
    assert "MAC: 28:cd:c1:00:01:02" in text
    assert "Last IP: 192.168.1.50, last join failed: 2 (network not found)" in text
    assert "00000000: h=====..TL" in text
    assert "hello from the log" in text
    assert "\x00" not in text
    assert max(len(c) for c in chunks) <= board.diagnostics.CHUNK_BYTES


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
    assert "No faults raised" in text
    assert "== WiFi ==\ncould not read: OSError(5)" in text
    assert "== End ==" in text


def test_capture_keeps_what_fits_and_counts_the_rest(board):
    capture = board.diagnostics._Capture(4)
    capture.write(bytearray(b"ab"))
    capture.write(bytearray(b"cde"))
    capture.write(bytearray(b"f"))
    assert bytes(capture.buf[: capture.length]) == b"abcd"
    assert capture.dropped == 2


def test_file_list_matches_update_file_checksums(board, tmp_path):
    from dev.build_update import make_file_line
    from dev.utilities import compare_board_files as cbf

    chunks, text = _report(board)
    section = text.split("== Files ==\n")[1].split("\n== ")[0]
    assert section.splitlines()[0] == "path bytes crc16"
    assert section.splitlines()[-1] == "2 files"
    assert max(len(c) for c in chunks) <= board.diagnostics.CHUNK_BYTES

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


def test_heap_map_skipped_where_capture_could_hang(board, monkeypatch):
    monkeypatch.setattr(board.diagnostics, "_gc_lock_is_reentrant", lambda: False)
    _, text = _report(board)
    assert "Skipped: on MicroPython before 1.25" in text
    assert board.console["dupterm"] is None
    assert "== End ==" in text


def test_capture_buffer_falls_back_to_the_minimum(board, monkeypatch):
    tried = []
    real = board.diagnostics._Capture

    def capture(size):
        tried.append(size)
        if size > board.diagnostics._MIN_MAP_BUFFER:
            raise MemoryError
        return real(size)

    monkeypatch.setattr(board.diagnostics, "_Capture", capture)
    result = board.diagnostics._capture_buffer(190000)
    assert tried[-1] == board.diagnostics._MIN_MAP_BUFFER
    assert len(result.buf) == board.diagnostics._MIN_MAP_BUFFER

    tried.clear()
    monkeypatch.setattr(board.diagnostics, "_MIN_MAP_BUFFER", 0)
    monkeypatch.setattr(board.diagnostics, "_Capture", lambda size: (_ for _ in ()).throw(MemoryError))
    assert board.diagnostics._capture_buffer(190000) is None
