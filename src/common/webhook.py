# Webhook messages: a few rare board events POSTed to one URL.
#
# This is the off-LAN sibling of origin.py.  Origin listens on the same
# network and hears every game event over UDP; a webhook lives somewhere on
# the internet and only hears the events worth a round trip: the board
# starting up, a fault raised or cleared, the end of a game, a change to the
# machine's adjustments or the board's settings, the switch health after a
# game, a software update found or installed, and a daily heartbeat.
#
# It is strictly opt-in.  The owner registers a URL and shared secret over
# the authenticated /api/webhook/target route.  With nothing registered this
# module is never imported: webhook_gate.py is the door every event
# comes through, and it looks at one byte of FRAM before it loads this file.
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
# Nothing here runs unless an event asks for it.  An event is queued by the
# code that raised it, and queueing it puts deliver() on the server's
# scheduler.  deliver() starts one send, and the send puts deliver() back on
# the scheduler only if more is waiting.  Sends wait for the end of a game:
# a TLS handshake holds the processor for seconds.  Delivery is best effort:
# a failed send is retried once, then the event is dropped.

from os import urandom

from micropython import const
from ubinascii import hexlify

# The FRAM record: a marker byte, the URL without its scheme, and the secret, both null padded.
# The marker says which scheme the URL has; any other value, including FRAM
# that has never held this record, reads as "no webhook".
_RECORD_FORMAT = "<B128s32s"
_MARKER_HTTPS = const(0x57)
_MARKER_HTTP = const(0x58)
# Longest URL (not counting https:// or http://) and secret the record holds, in bytes
MAX_URL_LENGTH = const(128)
MAX_SECRET_LENGTH = const(32)

# (url, secret as bytes) of the registered webhook, None when there is none, False until FRAM has been read
_target = False
# Events waiting to be sent, oldest first: [body, attempts so far]
_queue = []
# True while a request is out
_sending = False
# Messages queued since boot, sent as "n"
_counter = 0
# What the last attempt came to: an HTTP status code, or the text of the error
_last_result = None
# Random id of this power up, sent as "boot"
_boot_id = hexlify(urandom(4)).decode()
# Games finished since boot, for the heartbeat
_games = 0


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


def _write_record(url, secret):
    """Save the registration to FRAM, or blank the record when ``url`` is None."""
    from struct import pack

    import SPI_Store as fram
    from SPI_DataStore import memory_map

    if url is None:
        data = pack(_RECORD_FORMAT, 0, b"", b"")
    else:
        # The scheme lives in the marker byte, which leaves its 8 bytes for the rest of the URL
        secure = parse_url(url)[0]
        data = pack(_RECORD_FORMAT, _MARKER_HTTPS if secure else _MARKER_HTTP, url[8 if secure else 7 :].encode("utf-8"), secret.encode("utf-8"))
    fram.write(memory_map["webhook"]["start"], data)


def _load():
    """The registered (url, secret), or None.  FRAM is read once."""
    global _target
    if _target is False:
        _target = None
        try:
            from struct import unpack

            import SPI_Store as fram
            from SPI_DataStore import memory_map

            record = memory_map["webhook"]
            marker, rest, secret = unpack(_RECORD_FORMAT, fram.read(record["start"], record["size"]))
            if marker in (_MARKER_HTTPS, _MARKER_HTTP):
                url = ("https://" if marker == _MARKER_HTTPS else "http://") + rest.rstrip(b"\0").decode("utf-8")
                parse_url(url)
                _target = (url, secret.rstrip(b"\0"))
        except Exception:
            _target = None
    return _target


def _registered(target):
    """Remember a new registration (or None) everywhere it is cached and start from a clean slate."""
    global _target, _counter, _last_result
    import webhook_gate
    from phew.server import unschedule

    _target = target
    webhook_gate._webhook_registered = target is not None
    _counter = 0
    _last_result = None
    _queue.clear()
    unschedule(check_adjustments)
    unschedule(heartbeat)
    if target is not None:
        start()


def start():
    """Put the two timed events on the server's scheduler.  Called at boot and when a webhook is registered."""
    from phew.server import schedule

    # The operator's menu raises no event, so the adjustments are looked at every five minutes
    schedule(check_adjustments, 60000, 300000)
    schedule(heartbeat, 86400000, 86400000)


def set_target(url, secret):
    """Send webhook messages to ``url``, signed with ``secret``, and save the registration."""
    secure = parse_url(url)[0]
    if len(url.encode("utf-8")) - (8 if secure else 7) > MAX_URL_LENGTH or len(secret.encode("utf-8")) > MAX_SECRET_LENGTH:
        raise ValueError("url or secret is too long")
    _write_record(url, secret)
    _registered((url, secret.encode("utf-8")))


def clear_target():
    """Stop sending webhook messages and forget the saved registration."""
    _write_record(None, None)
    _registered(None)


def release_memory():
    """Drop the waiting events.  LowMemoryMode calls this before an update, which ends in a reboot."""
    _queue.clear()


def get_status():
    """The registered URL and how delivery is going.  Never includes the secret."""
    target = _load()
    failed = isinstance(_last_result, str)
    return {
        "url": target[0] if target else None,
        "queued": len(_queue),
        "last_status": None if failed else _last_result,
        "last_error": _last_result if failed else None,
    }


def send(message_type, data=None):
    """Queue an event and ask the scheduler to deliver it.  Does nothing when no webhook is registered."""
    global _counter

    if _load() is None:
        return

    try:
        from origin import get_machine_id
        from phew.server import schedule
        from ujson import dumps

        _counter += 1
        message = {"machine_id": get_machine_id(), "type": message_type, "boot": _boot_id, "n": _counter}
        if data is not None:
            message["data"] = data

        # Six events wait at most; the oldest is dropped for a new one.  A boot
        # sends up to four (fault, fault_cleared, reset, update_installed) and
        # a game sends two (end_of_game, switch_health).
        if len(_queue) >= 6:
            _queue.pop(0)
        _queue.append([dumps(message).encode(), 0])
        # A queue that was empty has no delivery on the way.  Ten seconds lets
        # the events of one moment (a boot, the end of a game) gather first.
        if len(_queue) == 1:
            schedule(deliver, 10000)
    except Exception as e:
        print("Error queueing webhook message:", e)


def game_ended(game_num, players):
    """Called once when a game is over: report it, and the switch health half a minute later."""
    global _games
    from phew.server import schedule

    _games += 1
    send("end_of_game", {"game_num": game_num, "players": players})
    schedule(send_switch_health, 30000)


def send_switch_health():
    """Queue "switch_health": [row, column, health percent, label] for every switch the game defines."""
    try:
        import Switches

        switches = [[s["row"], s["col"], s["val"], s["label"]] for s in Switches.get_diagnostics()]
        if switches:
            send("switch_health", {"switches": switches})
    except Exception as e:
        print("Error queueing webhook switch health:", e)


def check_adjustments(reported=[None]):
    """Scheduled every five minutes: queue "adjustments_changed" when the machine's adjustments differ from the last look.

    ``reported`` holds the checksum of that last look from one call to the next.
    """
    if _game_active():
        return
    try:
        from binascii import crc32

        import Adjustments

        # None on EM, which has no adjustments.  Elsewhere (start, end), then on
        # some systems the address of the game's own checksum, then the start
        # and end of up to two extra blocks.  Zeros mean "not on this game".
        ranges = Adjustments._get_range_from_gamedef()
        if not ranges or not ranges[0] or not ranges[1]:
            return
        checksum = 0
        for i in (0, 3, 5):
            if i < len(ranges) and ranges[i]:
                # The end address is the last byte of the block.  On System 11
                # it can be the game's checksum, which changes with the rest.
                checksum = crc32(Adjustments.shadowRam[ranges[i] : ranges[i + 1] + 1], checksum)

        # The first look since boot is remembered, not reported
        previous, reported[0] = reported[0], checksum
        if previous is not None and checksum != previous:
            # The same list the admin page shows: (name, active, populated) for each saved profile
            profile = None
            for name, active, _ in Adjustments.get_adjustments_status()["profiles"]:
                if active:
                    profile = name
            send("adjustments_changed", {"profile": profile})
    except Exception as e:
        print("Error checking adjustments for webhook:", e)


def setting_changed(name, old, new):
    """Queue "settings_changed" when a board setting went from ``old`` to a different ``new``."""
    if old != new:
        send("settings_changed", {"setting": name, "value": new})


def heartbeat(days=[0]):
    """Scheduled every 24 hours: queue "heartbeat", proof the board is alive and how it is doing.

    ``days`` counts the calls, which is the uptime: ticks_ms wraps too soon to measure it.
    """
    try:
        from gc import mem_free

        import SharedState as S

        days[0] += 1
        rssi = None
        try:
            import network

            rssi = network.WLAN(network.STA_IF).status("rssi")
        except Exception:
            pass
        send("heartbeat", {"uptime_days": days[0], "free_memory": mem_free(), "wifi_rssi": rssi, "games": _games, "faults": [f.split(":", 1)[0] for f in S.faults or []]})
    except Exception as e:
        print("Error queueing webhook heartbeat:", e)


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


def booted():
    """Start the timed checks and queue "reset", plus "update_installed" after an update."""
    start()
    send("reset", boot_data())
    update_installed()


def update_available(version, reported=[None]):
    """Queue "update_available" when an update check finds a version newer than the one running.

    ``reported`` holds the last version reported, so each is reported once per boot.
    """
    if not version:
        return
    try:
        from systemConfig import SystemVersion

        # "2.0.10" -> [2, 0, 10], so versions compare as numbers
        found = [int(part) for part in version.split(".")]
        running = [int(part) for part in SystemVersion.split(".")]
        if len(found) != 3 or found <= running or version == reported[0]:
            return
        reported[0] = version
        send("update_available", {"version": SystemVersion, "available": version})
    except Exception as e:
        print("Error queueing webhook update notice:", e)


def update_installed(rebooting=False):
    """Report the update that the last boot ended in.

    An update calls this with ``rebooting=True`` just before it restarts the
    board, to leave the version it replaced in a one-line file.  The next boot
    calls it plainly: the file is read and removed, and "update_installed" is
    queued when the version has changed.
    """
    try:
        from os import remove

        # systemConfig was imported before an update replaced its file, so while rebooting this is still the old version
        from systemConfig import SystemVersion

        if rebooting:
            if _load() is not None:
                with open("updated_from", "w") as f:
                    f.write(SystemVersion)
            return

        try:
            with open("updated_from") as f:
                previous = f.read().strip()
        except OSError:
            return
        remove("updated_from")
        if previous and previous != SystemVersion:
            send("update_installed", {"version": SystemVersion, "previous": previous})
    except Exception as e:
        print("Error reporting update to webhook:", e)


def _game_active():
    """True while a game is being played."""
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


class _RoomForTLS:
    """An SSLContext that holds room for the TLS buffers until the handshake starts.

    open_connection() looks up the host and connects first, and what that
    allocates could land in the only piece of memory large enough.  Without the
    room, creating this raises MemoryError before anything is sent.
    """

    def __init__(self, context):
        self.context = context
        self.room = [bytearray(17000), bytearray(4600)]

    def wrap_socket(self, sock, **options):
        from gc import collect

        self.room = None
        collect()
        return self.context.wrap_socket(sock, **options)


async def _post(body):
    """POST ``body`` to the registered URL and return the HTTP status code."""
    from gc import collect, mem_free

    import uasyncio
    from backend import hmac_sha256

    url, secret = _target
    secure, host, port, path = parse_url(url)
    host_header = host if port == (443 if secure else 80) else "%s:%d" % (host, port)
    signature = hexlify(hmac_sha256(secret, body)).decode()

    # Measured on a Pico W: a TLS handshake needs 30 to 34 KB free, depending on
    # the server's certificates (17 KB of it in one piece).  A plain http send
    # needs very little.  Starting without the memory fails anyway, and can
    # starve the rest of the board first.
    collect()
    if mem_free() < (34000 if secure else 16000):
        raise MemoryError("not enough free memory to send")

    context = None
    if secure:
        try:
            import ssl
        except ImportError:
            import ussl as ssl

        # Encrypt the connection, but skip the certificate: the board has no
        # root store to check it against, and working through the chain anyway
        # took a Pico W up to 6 of the handshake's 9 seconds.  The signature,
        # not TLS, is what lets the receiver trust the message.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.verify_mode = ssl.CERT_NONE
        context = _RoomForTLS(context)

    # Each step of the request gets 15 seconds
    reader, writer = await uasyncio.wait_for(uasyncio.open_connection(host, port, ssl=context), 15)
    try:
        writer.write(
            b"POST %s HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\nX-Vector-Signature: %s\r\nUser-Agent: Vector\r\nConnection: close\r\n\r\n"
            % (path.encode(), host_header.encode(), len(body), signature.encode())
        )
        writer.write(body)
        await uasyncio.wait_for(writer.drain(), 15)
        # b"HTTP/1.1 200" is 12 bytes: a fixed, short read.  Nothing after the
        # status code is needed, and an unbounded read lets a server fill the heap.
        head = await uasyncio.wait_for(reader.readexactly(12), 15)
        if not head.startswith(b"HTTP/"):
            raise ValueError("reply is not HTTP")
        return int(head[9:12])
    finally:
        writer.close()
        await writer.wait_closed()
        collect()


def _make_room():
    """Free what an https send needs, before anything of the send itself is in memory.

    Run before the sending task is made: its own variables would otherwise land
    above whatever garbage there is, in the middle of the memory it needs.
    """
    from gc import collect, mem_free

    if _load()[0].startswith("https"):
        from backend import unload_idle_code
        from discovery import move_devices_low

        unload_idle_code()
        collect()
        move_devices_low()
        if mem_free() < 35000:
            # 2 KB, and the update check fetches it again when somebody asks
            import SharedState

            SharedState.release = None
            SharedState.release_tried = 0
    collect()


def deliver():
    """Scheduler task: start sending the oldest waiting event, or put it off while a game is on or WiFi is down.

    The scheduler only calls plain functions, so the request itself runs as a
    task of its own and this returns at once.
    """
    global _sending

    if not _queue or _sending or _load() is None:
        return

    import uasyncio
    from phew import is_connected_to_wifi
    from phew.server import schedule

    if _game_active() or not is_connected_to_wifi():
        schedule(deliver, 10000)
        return
    try:
        _make_room()
    except Exception as e:
        print("Error making room for a webhook message:", e)
    _sending = True
    uasyncio.create_task(_send_oldest())


async def _send_oldest():
    """Send the oldest waiting event, then put deliver() back on the scheduler if anything is left."""
    global _sending, _last_result
    from phew.server import schedule

    entry = _queue[0]
    retry_ms = 30000
    cost = 5
    try:
        _last_result = await _post(entry[0])
        delivered = 200 <= _last_result < 300
    except Exception as e:
        _last_result = str(e) or type(e).__name__
        delivered = False
        # Nothing reached the server, and the memory is often back in a moment:
        # a web page was loading, or a small object sat in the wrong place.
        if isinstance(e, MemoryError) or "ENOMEM" in _last_result or "ALLOC_FAILED" in _last_result:
            retry_ms = 5000
            cost = 1
    entry[1] += cost
    _sending = False

    # The queue may have been cleared or trimmed while the request was out.
    # An event gets two attempts, or ten when the board is short of memory.
    if _queue and _queue[0] is entry and (delivered or entry[1] >= 10):
        _queue.pop(0)
    if _queue:
        schedule(deliver, 0 if delivered else retry_ms)
