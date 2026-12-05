"""
What the admin page's Download logs button sends: the
event log kept in FRAM, first so it gets out whatever happens next, then the
board's state (faults, WiFi), every file with its CRC16, and last the memory
summary and heap block map, whose buffer is the one large allocation.

Everything is produced as a stream of chunks of up to CHUNK_BYTES, so the web
server makes a handful of network sends instead of one per byte, and nothing
but the heap map is ever held in memory whole.
"""

import gc

# Bytes per chunk handed to the web server. Each chunk is one write and one
# drain, so this sets the number of network sends. Kept under one TCP segment
# (1460 bytes on WiFi) so a chunk never needs more than one packet buffer.
CHUNK_BYTES = 1024

# Where the file list starts: the board's whole filesystem
_FILES_ROOT = "/"

# Give the event loop a turn after hashing this many bytes, even if the
# chunk is not full yet, so a long file list does not hold everything up.
_HASH_BYTES_PER_TURN = 16384

# Smallest buffer worth trying for the heap map. Below this the map is mostly cut off.
_MIN_MAP_BUFFER = 2048

def report_stream():
    """Generator of byte chunks: the FRAM log first, so it gets out even if a
    later probe fails or the board falls over, then the diagnostic report."""
    yield b"== Log ==\n"
    from logger import logger_instance

    for chunk in logger_instance.get_logs_stream(CHUNK_BYTES):
        chunk = chunk.replace(b"\x00", b"")
        if chunk:
            yield chunk

    sections = (
        ("Board", _board_lines),
        ("Faults", _fault_lines),
        ("WiFi", _wifi_lines),
    )
    for title, lines in sections:
        yield _section(title, lines)

    yield b"\n== Files ==\n"
    for chunk in _file_list_chunks():
        yield chunk

    # last: its buffer is the one big allocation, so if that fails nothing else is lost
    yield _section("Memory", _memory_summary_lines)
    for chunk in _heap_map_chunks():
        yield chunk

    yield b"\n== End ==\n"


def _section(title, lines):
    """One section as a single chunk. Never raises: a failing probe becomes a line in the report."""
    out = [f"\n== {title} =="]
    try:
        out.extend(lines())
    except Exception as e:
        out.append(repr(e))
    out.append("")
    return "\n".join(out).encode("utf-8")


def _probe(label, read):
    try:
        return f"{label}: {read()}"
    except Exception as e:
        return f"{label}: {e!r}"


def _board_lines():
    import machine
    import SharedState as S
    import time

    def system():
        import systemConfig

        return f"{systemConfig.vectorSystem} {systemConfig.SystemVersion}"

    return [
        _probe("vector", lambda: S.VectorVersion),
        _probe("system", system),
        _probe("localtime", lambda: time.localtime()[:6]),
        _probe("ticks_ms", time.ticks_ms),
        _probe("reset_cause", machine.reset_cause),
        _probe("freq", machine.freq),
    ]


def _fault_lines():
    import SharedState as S

    return [str(fault) for fault in (S.faults or [])]


def _wifi_lines():
    import network
    from phew import is_connected_to_wifi
    from SPI_DataStore import read_record

    sta = network.WLAN(network.STA_IF)
    lines = [
        _probe("active", sta.active),
        _probe("connected", is_connected_to_wifi),
        _probe("status", sta.status),
        _probe("ssid_configured", lambda: read_record("configuration", 0)["ssid"]),
        _probe("ssid", lambda: sta.config("ssid")),
        _probe("rssi", lambda: sta.status("rssi")),
        _probe("channel", lambda: sta.config("channel")),
        _probe("pm", lambda: hex(sta.config("pm"))),
        _probe("mac", lambda: sta.config("mac").hex()),
        _probe("hostname", network.hostname),
        _probe("ifconfig", sta.ifconfig),
        # "<ip>!<code>" once a join has failed (#460)
        _probe("lastIP", lambda: read_record("extras", 0)["lastIP"]),
        _probe("ap_active", network.WLAN(network.AP_IF).active),
    ]
    try:
        import wifi_health
    except ImportError:
        return lines
    lines.append(_probe("wifi_health", wifi_health.status))
    return lines


def _memory_summary_lines():
    free_before = gc.mem_free()
    alloc_before = gc.mem_alloc()
    gc.collect()
    # mem_info(1) below prints the totals after collecting
    return [
        f"before collect: used {alloc_before} free {free_before}",
        _probe("threshold", gc.threshold),
    ]


try:
    from io import IOBase as _StreamBase
except ImportError:
    _StreamBase = object


class _Capture(_StreamBase):
    """A stream for os.dupterm (which only takes io.IOBase subclasses) that copies the board's console output into a
    fixed buffer. Never allocates per write, because it runs while the garbage
    collector is part way through printing its own table."""

    def __init__(self, size):
        self.buf = bytearray(size)
        self.mv = memoryview(self.buf)
        self.length = 0
        self.dropped = 0

    def write(self, data):
        n = len(data)
        # The block map arrives one character per call, tens of thousands of
        # them, so the single byte case touches nothing but an int.
        if n == 1:
            if self.length < len(self.buf):
                self.buf[self.length] = data[0]
                self.length += 1
            else:
                self.dropped += 1
            return 1
        room = len(self.buf) - self.length
        take = n if n <= room else room
        if take:
            self.mv[self.length : self.length + take] = data[:take] if take < n else data
            self.length += take
        self.dropped += n - take
        return n

    def readinto(self, buf):
        return None

    def ioctl(self, op, arg):
        return 0


def _capture_buffer(heap_bytes):
    """The largest buffer the heap can spare, up to what the whole map needs.

    The map prints one line per 64 blocks (1 KB of heap) of about 76
    characters, so 80 bytes per KB of heap always fits, before free runs are
    folded into one line."""
    size = (heap_bytes // 1024 + 1) * 80 + 1024
    while True:
        try:
            return _Capture(size)
        except MemoryError:
            if size <= _MIN_MAP_BUFFER:
                return None
            gc.collect()
            # halve, but make the last try exactly the minimum
            size = max(size // 2, _MIN_MAP_BUFFER)


def _gc_lock_is_reentrant():
    """MicroPython 1.25 made the GC lock that mem_info(1) holds re-entrant."""
    import sys

    return tuple(sys.implementation.version[:2]) >= (1, 25)


def _heap_map_chunks():
    """micropython.mem_info(1): the heap's summary, then every 16 byte block as
    one character. It only prints to the console, so mirror the console into a
    buffer while it runs, then stream that buffer out."""
    import micropython
    import os

    if not hasattr(os, "dupterm"):
        yield b"no os.dupterm\n"
        return

    if not _gc_lock_is_reentrant():
        # Before 1.25 the heap dump holds a lock that is not re-entrant, and the
        # capture runs Python while it is held: any allocation there would wait
        # on that lock forever and hang the board.
        yield b"map skipped (MicroPython < 1.25)\n"
        return

    gc.collect()
    heap_bytes = gc.mem_free() + gc.mem_alloc()
    capture = _capture_buffer(heap_bytes)
    if capture is None:
        yield b"map skipped (no memory for buffer)\n"
        return

    previous = None
    try:
        previous = os.dupterm(capture, 0)
        try:
            micropython.mem_info(1)
        finally:
            os.dupterm(previous, 0)
    except Exception as e:
        yield f"map failed: {e!r}\n".encode("utf-8")
        return

    length = capture.length
    mv = capture.mv
    for start in range(0, length, CHUNK_BYTES):
        yield bytes(mv[start : min(start + CHUNK_BYTES, length)])
    if capture.dropped:
        yield f"\n(truncated {capture.dropped} bytes)\n".encode("utf-8")

    # let the buffer go
    del mv
    capture = None
    gc.collect()


def _crc16_table():
    """CRC-16/CCITT-FALSE one byte at a time, the checksum update files carry per file."""
    table = []
    for i in range(256):
        crc = i << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
        table.append(crc & 0xFFFF)
    return table


def _file_crc16(path, table, buf):
    mv = memoryview(buf)
    crc = 0xFFFF
    size = 0
    with open(path, "rb") as f:
        while True:
            n = f.readinto(buf)
            if not n:
                break
            size += n
            for byte in buf if n == len(buf) else mv[:n]:
                crc = ((crc << 8) & 0xFFFF) ^ table[(crc >> 8) ^ byte]
    return size, crc


def _walk(top):
    """Every file under top, as a path without the leading slash, like update files name them."""
    import os

    try:
        entries = list(os.ilistdir(top))
    except OSError:
        return
    for entry in entries:
        name, kind = entry[0], entry[1]
        path = top.rstrip("/") + "/" + name
        if kind == 0x4000:
            yield from _walk(path)
        else:
            yield path


def _file_list_chunks():
    """One line per file on the board: path, size in bytes and CRC16. The CRC16
    is the same one each file's line in an update file carries as "checksum",
    so dev/utilities/compare_board_files.py can line the two up."""
    table = _crc16_table()
    buf = bytearray(512)
    out = []
    out_bytes = 0
    hashed = 0
    root = _FILES_ROOT
    for path in _walk(root):
        name = path[len(root) :].lstrip("/")
        try:
            size, crc = _file_crc16(path, table, buf)
            line = "{} {} {:04X}\n".format(name, size, crc)
        except Exception as e:
            size = 0
            line = "{} {!r}\n".format(name, e)
        if out and (out_bytes + len(line) > CHUNK_BYTES or hashed >= _HASH_BYTES_PER_TURN):
            yield "".join(out).encode("utf-8")
            out = []
            out_bytes = 0
            hashed = 0
        out.append(line)
        out_bytes += len(line)
        hashed += size
    if out:
        yield "".join(out).encode("utf-8")
