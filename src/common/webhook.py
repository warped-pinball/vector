# Webhook messages: a few rare board events POSTed to one URL.
#
# This is the off-LAN sibling of origin.py.  Origin listens on the same
# network and hears every game event over UDP; a webhook lives somewhere on
# the internet and only hears the events worth a round trip: the board
# starting up, a fault raised or cleared, the end of a game, a change to the
# machine's adjustments or the board's settings, the switch health after a
# game, a software update found or installed, and a daily heartbeat.  The live game
# state, scores and initials never go over a webhook, and nothing at all is
# sent while a game is being played: a TLS handshake holds the processor for
# seconds.
#
# It is strictly opt-in.  The owner registers a URL and shared secret over
# the authenticated /api/webhook/target route; with nothing registered this
# module sends nothing and opens no connections.
#
# Each request is:
#
#     POST <url>
#     Content-Type: application/json
#     X-Vector-Signature: <64 hex chars of HMAC-SHA256(secret, body)>
#
#     {"machine_id": "...", "type": "end_of_game", "boot": "9f3a61c2", "n": 7, "data": {...}}
#
# The body has the same shape as an Origin message.  "boot" is a random id
# picked at every power up and "n" counts up from 1 after it ("reset" is
# usually the first), so a receiver can spot a gap or a replay.
#
# The URL may be https:// or http://.  Plain http skips the TLS handshake,
# which is the expensive part of a send (about 30 KB of RAM and seconds of
# processor time); the signature still proves who sent the message.
#
# Unlike Origin's target, the registration is saved in FRAM (the "webhook"
# record of SPI_DataStore): a listener on the internet cannot notice a reboot
# and re-register the way Origin does.  FRAM survives updates; a factory reset
# blanks the record.
#
# Delivery is best effort.  Events wait in a short RAM queue and are sent by
# a background task, never from the code that raised them, so a slow or
# unreachable server cannot stall score tracking.  The task holds everything
# back while a game is active and for a few seconds after it.  A failed send
# is retried once; after that the event is dropped.

from micropython import const

# The FRAM record is a marker byte, the URL and the secret, both null padded
_RECORD_FORMAT = "<B160s64s"
# Marker byte of a saved registration.  Anything else, including FRAM that has
# never held this record, reads as "no webhook".
_REGISTERED = const(0x57)
# Longest URL and secret the record holds, in bytes
MAX_URL_LENGTH = const(160)
MAX_SECRET_LENGTH = const(64)
# Events waiting to be sent; the oldest is dropped when a new one arrives on a full queue.
# A boot sends up to four (fault, fault_cleared, reset, update_installed) and
# a game sends two (end_of_game, switch_health).
_MAX_QUEUE = const(6)
# Attempts per event before it is dropped
_MAX_ATTEMPTS = const(2)
# Wait before retrying a failed send
_RETRY_DELAY_MS = const(30000)
# Give up on a single request after this long
_REQUEST_TIMEOUT_S = const(15)
# Free heap a send needs before it starts.  A TLS handshake peaks near 35 KB
# and fails outright below about 28 KB free; a plain http send needs very little.
_MIN_FREE_TLS = const(64000)
_MIN_FREE_PLAIN = const(16000)
# Bytes of the reply that are read: b"HTTP/1.1 200".  Nothing after the status
# code is needed, and an unbounded read lets a server fill the heap.
_STATUS_HEAD_LENGTH = const(12)
# After a game ends, wait this long before sending anything
_QUIET_AFTER_GAME_MS = const(10000)
# After a game ends, wait this long before reporting the switch health
_SWITCH_HEALTH_DELAY_MS = const(30000)
# How often the adjustments are checked for a change while no game is active
_ADJUSTMENTS_CHECK_MS = const(30000)
# Seconds between heartbeats.  The first is sent this long after boot; "reset" covers the start.
_HEARTBEAT_S = const(86400)
# Written by an update just before it reboots, read and removed on the next
# boot.  Holds the version the update replaced.
_UPDATE_MARKER = "updated_from"

_url = None
_secret = None
_loaded = False
_counter = 0
_queue = []
_last_status = None
_last_error = None
_boot_id = None
# ticks_ms when the last game ended, or None when no game has ended since boot
_game_ended_at = None
_game_was_active = False
_switch_health_due = False
# crc32 of the adjustments last reported (or first seen), and of the last check
_adjustments_reported = None
_adjustments_seen = None
# Milliseconds since the delivery task started, and the uptime the next heartbeat is due at
_uptime_ms = 0
_next_heartbeat_s = _HEARTBEAT_S
_games_since_boot = 0
# Newest version already reported by "update_available"
_update_reported = None


def _write_record(url, secret):
    """Save the registration to FRAM, or blank the record when ``url`` is None."""
    from struct import pack

    import SPI_Store as fram
    from SPI_DataStore import memory_map

    if url is None:
        data = pack(_RECORD_FORMAT, 0, b"", b"")
    else:
        data = pack(_RECORD_FORMAT, _REGISTERED, url.encode("utf-8"), secret.encode("utf-8"))
    fram.write(memory_map["webhook"]["start"], data)


def _load():
    """Read the saved registration once, on first use."""
    global _url, _secret, _loaded
    if _loaded:
        return
    _loaded = True
    _url = None
    _secret = None
    try:
        from struct import unpack

        import SPI_Store as fram
        from SPI_DataStore import memory_map

        record = memory_map["webhook"]
        marker, url, secret = unpack(_RECORD_FORMAT, fram.read(record["start"], record["size"]))
        if marker != _REGISTERED:
            return
        url = url.rstrip(b"\0").decode("utf-8")
        parse_url(url)
        _url = url
        _secret = secret.rstrip(b"\0")
    except Exception:
        _url = None
        _secret = None


def parse_url(url):
    """Split an https or http URL into (secure, host, port, path), or raise ValueError."""
    if url.startswith("https://"):
        secure = True
        rest = url[8:]
    elif url.startswith("http://"):
        secure = False
        rest = url[7:]
    else:
        raise ValueError("url must start with https:// or http://")
    slash = rest.find("/")
    if slash == -1:
        host_port, path = rest, "/"
    else:
        host_port, path = rest[:slash], rest[slash:]
    if ":" in host_port:
        host, port = host_port.split(":", 1)
        port = int(port)
    else:
        host, port = host_port, 443 if secure else 80
    if not host:
        raise ValueError("url has no host")
    return secure, host, port, path


def set_target(url, secret):
    """Send webhook messages to ``url``, signed with ``secret``, and save the registration."""
    global _url, _secret, _loaded, _counter, _last_status, _last_error

    parse_url(url)
    if len(url.encode("utf-8")) > MAX_URL_LENGTH or len(secret.encode("utf-8")) > MAX_SECRET_LENGTH:
        raise ValueError("url or secret is too long")
    _write_record(url, secret)
    _url = url
    _secret = secret.encode("utf-8")
    _loaded = True
    _counter = 0
    _queue.clear()
    _last_status = None
    _last_error = None


def clear_target():
    """Stop sending webhook messages and forget the saved registration."""
    global _url, _secret, _loaded, _counter

    _write_record(None, None)
    _url = None
    _secret = None
    _loaded = True
    _counter = 0
    _queue.clear()


def release_memory():
    """Drop the waiting events.  LowMemoryMode calls this before an update, which ends in a reboot."""
    _queue.clear()


def get_status():
    """The registered URL and how delivery is going ("in_game": sends are held until the game ends).  Never includes the secret."""
    _load()
    return {
        "url": _url,
        "queued": len(_queue),
        "in_game": _game_was_active,
        "last_status": _last_status,
        "last_error": _last_error,
    }


def send(message_type, data=None):
    """Queue an event for delivery.  Does nothing when no webhook is registered."""
    global _counter

    _load()
    if _url is None:
        return

    try:
        from origin import get_machine_id
        from ujson import dumps

        _counter += 1
        message = {"machine_id": get_machine_id(), "type": message_type, "boot": _get_boot_id(), "n": _counter}
        if data is not None:
            message["data"] = data

        if len(_queue) >= _MAX_QUEUE:
            _queue.pop(0)
        # [body, attempts so far, earliest next attempt in ticks_ms]
        _queue.append([dumps(message).encode(), 0, 0])
    except Exception as e:
        print("Error queueing webhook message:", e)


def _get_boot_id():
    """A random id picked once per power up, so a receiver can tell one boot's "n" from another's."""
    global _boot_id
    if _boot_id is None:
        from os import urandom

        from ubinascii import hexlify

        _boot_id = hexlify(urandom(4)).decode()
    return _boot_id


def boot_data():
    """Details sent with the "reset" event: which firmware and game this board runs."""
    data = {}
    try:
        import SharedState as S
        from systemConfig import SystemVersion, vectorSystem

        data["version"] = SystemVersion
        data["system"] = vectorSystem
        data["game"] = S.gdata.get("GameInfo", {}).get("GameName")
    except Exception as e:
        print("Error reading webhook boot data:", e)
    return data


def _version_key(version):
    """ "2.0.10" -> (2, 0, 10), so versions compare as numbers.  None when it is not three numbers."""
    try:
        parts = tuple(int(part) for part in version.split("."))
        return parts if len(parts) == 3 else None
    except Exception:
        return None


def update_available(version):
    """Queue "update_available" the first time an update check finds a version newer than the one running."""
    global _update_reported

    try:
        from systemConfig import SystemVersion

        found, running = _version_key(version), _version_key(SystemVersion)
        if found is None or running is None or found <= running or version == _update_reported:
            return
        _update_reported = version
        send("update_available", {"version": SystemVersion, "available": version})
    except Exception as e:
        print("Error queueing webhook update notice:", e)


def note_update():
    """Called by an update just before it reboots: leave the running version where the next boot finds it."""
    _load()
    if _url is None:
        return
    try:
        # systemConfig was imported before the update replaced its file, so this is still the old version
        from systemConfig import SystemVersion

        with open(_UPDATE_MARKER, "w") as f:
            f.write(SystemVersion)
    except Exception as e:
        print("Error noting update for webhook:", e)


def report_update():
    """Called once after boot: queue "update_installed" when the last boot ended in an update."""
    try:
        from os import remove

        try:
            with open(_UPDATE_MARKER) as f:
                previous = f.read().strip()
        except OSError:
            return
        remove(_UPDATE_MARKER)

        from systemConfig import SystemVersion

        if previous and previous != SystemVersion:
            send("update_installed", {"version": SystemVersion, "previous": previous})
    except Exception as e:
        print("Error queueing webhook update report:", e)


def _send_heartbeat():
    """Queue "heartbeat": proof the board is alive, and how it is doing."""
    try:
        from gc import mem_free

        import SharedState as S

        rssi = None
        try:
            import network

            rssi = network.WLAN(network.STA_IF).status("rssi")
        except Exception:
            pass
        send("heartbeat", {"uptime_s": _uptime_ms // 1000, "free_memory": mem_free(), "wifi_rssi": rssi, "games": _games_since_boot, "faults": [f.split(":", 1)[0] for f in S.faults or []]})
    except Exception as e:
        print("Error queueing webhook heartbeat:", e)


def _game_active():
    """True while a game is being played.  Nothing is sent then."""
    try:
        import DataMapper

        return bool(DataMapper.get_game_active())
    except Exception:
        pass
    try:
        # EM boards have no DataMapper.get_game_active; their score tracker keeps this flag
        import SharedState as S

        return bool(S.game_status.get("game_active"))
    except Exception:
        return False


def _check_adjustments():
    """Queue "adjustments_changed" once the machine's adjustments differ from the last report and have settled."""
    global _adjustments_reported, _adjustments_seen

    try:
        from binascii import crc32

        import Adjustments

        # (start, end, ...) on boards that keep adjustments in shadow RAM, None on the rest
        adjustment_range = Adjustments._get_range_from_gamedef()
        if not adjustment_range or not adjustment_range[0] or not adjustment_range[1]:
            return
        checksum = crc32(Adjustments.shadowRam[adjustment_range[0] : adjustment_range[1]])

        if _adjustments_reported is None:
            # First look since boot or registration: remember it, report nothing
            _adjustments_reported = checksum
        elif checksum != _adjustments_reported and checksum == _adjustments_seen:
            # Changed, and the same on two checks in a row: the operator has left the menu
            _adjustments_reported = checksum
            profile = None
            index = Adjustments.get_active_adjustment()
            if index is not None:
                profile = Adjustments.get_names()[index]
            send("adjustments_changed", {"profile": profile})
        _adjustments_seen = checksum
    except Exception as e:
        print("Error checking adjustments for webhook:", e)


def _send_switch_health():
    """Queue "switch_health": [row, column, health percent, label] for every switch the game defines."""
    try:
        import Switches

        switches = [[s["row"], s["col"], s["val"], s["label"]] for s in Switches.get_diagnostics()]
        if switches:
            send("switch_health", {"switches": switches})
    except Exception as e:
        print("Error queueing webhook switch health:", e)


async def _post(body):
    """POST ``body`` to the registered URL and return the HTTP status code."""
    from gc import collect, mem_free

    import uasyncio
    from backend import hmac_sha256
    from ubinascii import hexlify

    secure, host, port, path = parse_url(_url)
    host_header = host if port == (443 if secure else 80) else "%s:%d" % (host, port)
    signature = hexlify(hmac_sha256(_secret, body)).decode()

    # The TLS handshake needs a large block of free memory.  Starting one
    # without it fails anyway, and can starve the rest of the board first.
    collect()
    if mem_free() < (_MIN_FREE_TLS if secure else _MIN_FREE_PLAIN):
        raise MemoryError("not enough free memory to send")

    context = None
    if secure:
        try:
            import ssl
        except ImportError:
            import ussl as ssl

        # Matches mrequests: encrypt the connection, but don't fail on a
        # certificate the board has no root store to check.  The signature, not
        # TLS, is what lets the receiver trust the message.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if hasattr(ssl, "CERT_OPTIONAL"):
            context.verify_mode = ssl.CERT_OPTIONAL

    reader, writer = await uasyncio.wait_for(uasyncio.open_connection(host, port, ssl=context), _REQUEST_TIMEOUT_S)
    try:
        writer.write(
            b"POST %s HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\nX-Vector-Signature: %s\r\nUser-Agent: Vector\r\nConnection: close\r\n\r\n"
            % (path.encode(), host_header.encode(), len(body), signature.encode())
        )
        writer.write(body)
        await uasyncio.wait_for(writer.drain(), _REQUEST_TIMEOUT_S)
        # b"HTTP/1.1 200": a fixed, short read.  The rest of the reply is never read.
        head = await uasyncio.wait_for(reader.readexactly(_STATUS_HEAD_LENGTH), _REQUEST_TIMEOUT_S)
        if not head.startswith(b"HTTP/"):
            raise ValueError("reply is not HTTP")
        return int(head[9:12])
    finally:
        writer.close()
        await writer.wait_closed()
        collect()


async def run():
    """Background task: watch for the events this module raises itself and deliver the queue, one event at a time."""
    global _last_status, _last_error, _game_ended_at, _game_was_active, _switch_health_due, _adjustments_reported
    global _uptime_ms, _next_heartbeat_s, _games_since_boot
    from time import ticks_add, ticks_diff, ticks_ms

    import phew.server
    import uasyncio
    from phew import is_connected_to_wifi

    # The machine is still filling its RAM right after power up; look at the adjustments once it has settled
    next_adjustments_check = ticks_add(ticks_ms(), _ADJUSTMENTS_CHECK_MS)
    last_tick = ticks_ms()

    while True:
        await uasyncio.sleep_ms(1000)

        # ticks_ms wraps every 12 days, so uptime is added up a second at a time
        now = ticks_ms()
        _uptime_ms += ticks_diff(now, last_tick)
        last_tick = now

        _load()
        # An update halts the schedule to free memory; a TLS handshake would undo that
        if _url is None or phew.server._halt_schedule:
            # Take a fresh look at the adjustments when a webhook is registered later
            _adjustments_reported = None
            continue

        # Nothing is sent, checked or queued by this task while a game is being played
        if _game_active():
            _game_was_active = True
            continue
        if _game_was_active:
            _game_was_active = False
            _game_ended_at = now
            _switch_health_due = True
            _games_since_boot += 1
        if _game_ended_at is not None:
            since_game = ticks_diff(now, _game_ended_at)
            if since_game < _QUIET_AFTER_GAME_MS:
                continue
            if _switch_health_due and since_game >= _SWITCH_HEALTH_DELAY_MS:
                _switch_health_due = False
                _send_switch_health()

        if ticks_diff(now, next_adjustments_check) >= 0:
            next_adjustments_check = ticks_add(now, _ADJUSTMENTS_CHECK_MS)
            _check_adjustments()

        if _uptime_ms // 1000 >= _next_heartbeat_s:
            _next_heartbeat_s = _uptime_ms // 1000 + _HEARTBEAT_S
            _send_heartbeat()

        if not _queue:
            continue
        entry = _queue[0]
        if ticks_diff(ticks_ms(), entry[2]) < 0 or not is_connected_to_wifi():
            continue

        entry[1] += 1
        try:
            status = await _post(entry[0])
            _last_status = status
            _last_error = None
            delivered = 200 <= status < 300
        except Exception as e:
            _last_status = None
            _last_error = str(e) or type(e).__name__
            delivered = False

        # The queue may have been cleared or trimmed while the request was out
        if not _queue or _queue[0] is not entry:
            continue
        if delivered or entry[1] >= _MAX_ATTEMPTS:
            _queue.pop(0)
        else:
            entry[2] = ticks_add(ticks_ms(), _RETRY_DELAY_MS)
