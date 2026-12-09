"""
What the admin page's Download logs button sends, as a stream of text chunks:
the FRAM event log first, so it gets out whatever happens next, then the
board, faults and WiFi state, every file with its CRC16, and last the heap map.

Each chunk is one network send, so lines are grouped into chunks of about
_CHUNK bytes instead of being sent one at a time. The web server gives the
event loop a turn after every chunk, so the board keeps running its other
tasks during a download; an empty chunk is a turn with nothing to send.
"""

import gc

from micropython import const

# under one TCP segment (1460 bytes on WiFi)
_CHUNK = const(1024)
# Give the event loop a turn after hashing this many bytes, part way through
# a file too, so a large file never holds up game polling or anything else.
_HASH_TURN = const(4096)
# smallest heap map buffer worth having
_MIN_MAP = const(2048)

# where the file list starts: the board's whole filesystem
_FILES_ROOT = "/"


def report_stream():
    yield b"== Log ==\n"
    from logger import logger_instance

    for chunk in logger_instance.get_logs_stream(_CHUNK):
        chunk = chunk.replace(b"\x00", b"")
        if chunk:
            yield chunk

    # a section that fails becomes a line in the report, and the rest still goes out
    for title, section in (("Board", _board), ("Faults", _faults), ("WiFi", _wifi)):
        try:
            text = section()
        except Exception as e:
            text = repr(e) + "\n"
        yield f"\n== {title} ==\n{text}".encode()

    yield b"\n== Files ==\n"
    yield from _files()

    # last: its buffer is the one big allocation, so if that fails nothing else is lost
    yield f"\n== Memory ==\nbefore collect: used {gc.mem_alloc()} free {gc.mem_free()}\n".encode()
    yield from _heap_map()

    yield b"\n== End ==\n"


def _line(label, read):
    """One "label: value" line. A value that cannot be read shows its error instead."""
    try:
        return f"{label}: {read()}\n"
    except Exception as e:
        return f"{label}: {e!r}\n"


def _board():
    import time

    import machine
    import SharedState
    import systemConfig

    return (
        _line("vector", lambda: SharedState.VectorVersion)
        + _line("system", lambda: f"{systemConfig.vectorSystem} {systemConfig.SystemVersion}")
        + _line("localtime", lambda: time.localtime()[:6])
        + _line("ticks_ms", time.ticks_ms)
        + _line("reset_cause", machine.reset_cause)
        + _line("freq", machine.freq)
    )


def _faults():
    import SharedState

    return "".join(f"{fault}\n" for fault in SharedState.faults or [])


def _wifi():
    import network
    import wifi_health
    from phew import is_connected_to_wifi
    from SPI_DataStore import read_record

    sta = network.WLAN(network.STA_IF)
    return (
        _line("active", sta.active)
        + _line("connected", is_connected_to_wifi)
        + _line("status", sta.status)
        + _line("ssid_configured", lambda: read_record("configuration", 0)["ssid"])
        + _line("ssid", lambda: sta.config("ssid"))
        + _line("rssi", lambda: sta.status("rssi"))
        + _line("channel", lambda: sta.config("channel"))
        + _line("pm", lambda: hex(sta.config("pm")))
        + _line("mac", lambda: sta.config("mac").hex())
        + _line("hostname", network.hostname)
        + _line("ifconfig", sta.ifconfig)
        # "<ip>!<code>" once a join has failed
        + _line("lastIP", lambda: read_record("extras", 0)["lastIP"])
        + _line("ap_active", network.WLAN(network.AP_IF).active)
        + _line("wifi_health", wifi_health.status)
    )


def _files():
    """One line per file on the board: path, size and CRC16. It is the CRC16
    each file carries as "checksum" in an update file, so
    dev/utilities/compare_board_files.py can line the two up."""
    import os

    # CRC-16/CCITT-FALSE, a byte at a time through a table
    table = []
    for i in range(256):
        crc = i << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
        table.append(crc & 0xFFFF)

    buf = bytearray(512)
    out = ""
    hashed = 0
    folders = [_FILES_ROOT.rstrip("/")]
    while folders:
        folder = folders.pop()
        try:
            entries = sorted(os.ilistdir(folder or "/"))
        except OSError:
            continue
        for entry in entries:
            path = f"{folder}/{entry[0]}"
            if entry[1] == 0x4000:
                folders.append(path)
                continue
            # named without the leading slash, like update files name them
            name = path[len(_FILES_ROOT.rstrip("/")) + 1 :]
            try:
                crc = 0xFFFF
                size = 0
                with open(path, "rb") as f:
                    while True:
                        n = f.readinto(buf)
                        if not n:
                            break
                        size += n
                        for byte in memoryview(buf)[:n]:
                            crc = ((crc << 8) & 0xFFFF) ^ table[(crc >> 8) ^ byte]
                        hashed += n
                        if hashed >= _HASH_TURN:
                            # nothing to send yet: an empty chunk only hands the event loop its turn
                            yield b""
                            hashed = 0
                out += f"{name} {size} {crc:04X}\n"
            except Exception as e:
                out += f"{name} {e!r}\n"
            if len(out) >= _CHUNK - 100:
                yield out.encode()
                out = ""
    if out:
        yield out.encode()


try:
    from io import IOBase
except ImportError:
    IOBase = object


class _Console(IOBase):
    """Collects what the board prints to its console. os.dupterm only takes an
    io.IOBase subclass, which is why this is a class.

    write() must not allocate: it runs while the garbage collector is part way
    through printing its own table, one character per call."""

    def __init__(self, size):
        self.buf = bytearray(size)
        self.length = 0

    def write(self, data):
        for byte in data:
            if self.length < len(self.buf):
                self.buf[self.length] = byte
                self.length += 1
        return len(data)

    def readinto(self, buf):
        return None

    def ioctl(self, op, arg):
        return 0


def _heap_map():
    """micropython.mem_info(1): the heap's totals, then every 16 byte block as
    one character. It only prints to the console, so the console is copied into
    a buffer while it runs."""
    import os
    import sys

    import micropython

    # Before MicroPython 1.25 the heap dump holds a lock that is not
    # re-entrant, and the copy runs Python while it is held, which would hang.
    if not hasattr(os, "dupterm") or tuple(sys.implementation.version[:2]) < (1, 25):
        yield b"map skipped (needs MicroPython 1.25)\n"
        return

    gc.collect()
    # The map prints about 76 characters per KB of heap. Take what the whole
    # map needs, or failing that enough for the totals and the start of it.
    console = None
    for size in ((gc.mem_free() + gc.mem_alloc()) // 1024 * 80 + 1024, _MIN_MAP):
        try:
            console = _Console(size)
            break
        except MemoryError:
            gc.collect()
    if console is None:
        yield b"map skipped (no memory for buffer)\n"
        return

    try:
        previous = os.dupterm(console, 0)
        try:
            micropython.mem_info(1)
        finally:
            os.dupterm(previous, 0)
    except Exception as e:
        yield f"map failed: {e!r}\n".encode()
        return

    for start in range(0, console.length, _CHUNK):
        yield bytes(console.buf[start : min(start + _CHUNK, console.length)])
    if console.length == len(console.buf):
        yield b"\n(map cut off: buffer full)\n"
