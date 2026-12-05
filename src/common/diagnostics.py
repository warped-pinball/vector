"""
What the admin page's Download logs button sends: the
event log kept in FRAM, first so it gets out whatever happens next, then the
board's state right now (faults, WiFi, memory, with the heap's block by block
map) and every file on the board with its CRC16.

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

# cyw43 link status, which is what WLAN.status() returns on the Pico W and Pico 2 W
_LINK_STATUS = {
    0: "link down",
    1: "joining",
    2: "joined, no IP address yet (DHCP has not answered)",
    3: "connected with an IP address",
    -1: "join failed",
    -2: "network not found",
    -3: "password rejected",
}

# Why the board last failed to join, stored after the last IP in FRAM
_LAST_FAILURE = {
    1: "password rejected",
    2: "network not found",
    3: "joined but got no IP address",
    4: "other",
}


def report_stream():
    """Generator of byte chunks: the FRAM log first, so it gets out even if a
    later probe fails or the board falls over, then the diagnostic report."""
    yield b"== Log (oldest first) ==\n"
    from logger import logger_instance

    for chunk in logger_instance.get_logs_stream(CHUNK_BYTES):
        chunk = chunk.replace(b"\x00", b"")
        if chunk:
            yield chunk

    sections = (
        ("Board", _board_lines),
        ("Faults", _fault_lines),
        ("WiFi", _wifi_lines),
        ("Memory", _memory_summary_lines),
    )
    for title, lines in sections:
        yield _section(title, lines)

    yield b"\n== Heap block map ==\n"
    for chunk in _heap_map_chunks():
        yield chunk

    yield b"\n== Files ==\n"
    for chunk in _file_list_chunks():
        yield chunk

    yield b"\n== End ==\n"


def _section(title, lines):
    """One section as a single chunk. Never raises: a failing probe becomes a line in the report."""
    out = [f"\n== {title} =="]
    try:
        out.extend(lines())
    except Exception as e:
        out.append(f"could not read: {e!r}")
    out.append("")
    return "\n".join(out).encode("utf-8")


def _probe(label, read):
    try:
        return f"{label}: {read()}"
    except Exception as e:
        return f"{label}: unavailable ({e!r})"


def _board_lines():
    import machine
    import SharedState as S
    import time

    lines = [_probe("Vector version", lambda: S.VectorVersion)]

    def system():
        import systemConfig

        return f"{systemConfig.vectorSystem} {systemConfig.SystemVersion}"

    lines.append(_probe("System", system))
    lines.append(_probe("Board clock", lambda: "{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(*time.localtime()[:6])))
    lines.append(_probe("Milliseconds since boot (wraps every 12 days)", time.ticks_ms))

    def reset_cause():
        cause = machine.reset_cause()
        names = {
            getattr(machine, "PWRON_RESET", None): "power on",
            getattr(machine, "WDT_RESET", None): "watchdog",
            getattr(machine, "HARD_RESET", None): "hard reset",
            getattr(machine, "SOFT_RESET", None): "soft reset",
            getattr(machine, "DEEPSLEEP_RESET", None): "deep sleep",
        }
        return f"{cause} ({names.get(cause, 'unknown')})"

    lines.append(_probe("Reset cause", reset_cause))
    lines.append(_probe("CPU frequency (Hz)", machine.freq))
    return lines


def _fault_lines():
    import SharedState as S

    faults = S.faults if isinstance(S.faults, list) else []
    if not faults:
        return ["No faults raised"]
    return [f"{len(faults)} raised:"] + [f"  {fault}" for fault in faults]


def _wifi_lines():
    import network

    sta = network.WLAN(network.STA_IF)
    lines = [_probe("Station interface active", sta.active)]

    def connected():
        from phew import is_connected_to_wifi

        return is_connected_to_wifi()

    lines.append(_probe("Connected", connected))

    def link_status():
        status = sta.status()
        return f"{status} ({_LINK_STATUS.get(status, 'unknown')})"

    lines.append(_probe("Link status", link_status))

    def configured_ssid():
        from SPI_DataStore import read_record

        return read_record("configuration", 0)["ssid"]

    lines.append(_probe("Configured SSID", configured_ssid))
    lines.append(_probe("Joined SSID", lambda: sta.config("ssid")))
    lines.append(_probe("Signal (RSSI, dBm)", lambda: sta.status("rssi")))
    lines.append(_probe("Channel", lambda: sta.config("channel")))
    lines.append(_probe("Power management", lambda: hex(sta.config("pm"))))
    lines.append(_probe("MAC", lambda: ":".join("{:02x}".format(b) for b in sta.config("mac"))))
    lines.append(_probe("Hostname", network.hostname))
    lines.append(_probe("IP / netmask / gateway / DNS", lambda: " / ".join(sta.ifconfig())))

    def last_ip_record():
        # The last IP the board got. Newer firmware stores why the last join
        # failed after it, as "<ip>!<code>"; a successful join clears that.
        from SPI_DataStore import read_record

        value = read_record("extras", 0)["lastIP"]
        ip, _, code = value.partition("!")
        if not code:
            return f"{ip} (no join failure recorded)"
        try:
            reason = _LAST_FAILURE.get(int(code), "unknown")
        except ValueError:
            reason = "unknown"
        return f"{ip}, last join failed: {code} ({reason})"

    lines.append(_probe("Last IP", last_ip_record))

    ap = network.WLAN(network.AP_IF)
    lines.append(_probe("Setup access point active", ap.active))

    # Radio health counters, on firmware that has the WiFi watchdog
    try:
        import wifi_health
    except ImportError:
        wifi_health = None
    if wifi_health is not None:
        try:
            for key, value in sorted(wifi_health.status().items()):
                lines.append(f"{key}: {value}")
        except Exception as e:
            lines.append(f"Radio health: unavailable ({e!r})")
    return lines


def _memory_summary_lines():
    free_before = gc.mem_free()
    alloc_before = gc.mem_alloc()
    gc.collect()
    free = gc.mem_free()
    alloc = gc.mem_alloc()
    lines = [
        f"Heap size: {free + alloc} bytes",
        f"Before collecting: {alloc_before} used, {free_before} free",
        f"After collecting: {alloc} used, {free} free",
        _probe("Collection threshold", lambda: gc.threshold()),
    ]
    return lines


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
        yield b"Not available: this firmware has no os.dupterm to capture it with\n"
        return

    if not _gc_lock_is_reentrant():
        # Before 1.25 the heap dump holds a lock that is not re-entrant, and the
        # capture runs Python while it is held: any allocation there would wait
        # on that lock forever and hang the board.
        yield b"Skipped: on MicroPython before 1.25, capturing the map could hang the board\n"
        return

    gc.collect()
    heap_bytes = gc.mem_free() + gc.mem_alloc()
    capture = _capture_buffer(heap_bytes)
    if capture is None:
        yield b"Not captured: the heap had no room for a buffer to hold it\n"
        return

    previous = None
    try:
        previous = os.dupterm(capture, 0)
        try:
            micropython.mem_info(1)
        finally:
            os.dupterm(previous, 0)
    except Exception as e:
        yield f"Not captured: {e!r}\n".encode("utf-8")
        return

    yield (
        b"One character per 16 byte block: . free, = continues the allocation to its left,\n"
        b"and the first block of each allocation shows its type: T tuple, L list, D dict,\n"
        b"S str or bytes, A bytearray or array, F float, B function, M module, h anything else\n"
    )

    length = capture.length
    mv = capture.mv
    for start in range(0, length, CHUNK_BYTES):
        yield bytes(mv[start : min(start + CHUNK_BYTES, length)])
    if capture.dropped:
        yield f"\n(cut off: the last {capture.dropped} bytes did not fit in the {len(capture.buf)} byte buffer)\n".encode("utf-8")

    # let the buffer go before the log is streamed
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
    yield b"path bytes crc16\n"
    table = _crc16_table()
    buf = bytearray(512)
    out = []
    out_bytes = 0
    hashed = 0
    count = 0
    root = _FILES_ROOT
    for path in _walk(root):
        name = path[len(root) :].lstrip("/")
        try:
            size, crc = _file_crc16(path, table, buf)
            line = "{} {} {:04X}\n".format(name, size, crc)
        except Exception as e:
            size = 0
            line = "{} unreadable ({!r})\n".format(name, e)
        if out and (out_bytes + len(line) > CHUNK_BYTES or hashed >= _HASH_BYTES_PER_TURN):
            yield "".join(out).encode("utf-8")
            out = []
            out_bytes = 0
            hashed = 0
        out.append(line)
        out_bytes += len(line)
        hashed += size
        count += 1
    if out:
        yield "".join(out).encode("utf-8")
    yield "{} files\n".format(count).encode("utf-8")
