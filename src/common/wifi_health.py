# Notices when the wifi radio stays joined to the network but stops sending,
# and restarts the radio. The Pico itself keeps running, so a game in progress
# and its scores are not disturbed.
#
# What it looks like on a board: the network stack reports out of memory once,
# and from then on every send fails with -1 (a low level network interface
# error) while the radio still says it is connected. The periodic wifi check
# only asks "am I connected?", so it never acts, and until now the only way out
# was to power the machine off and on.
import time

from logger import logger_instance as Log

# errno values that mean the radio driver could not take the packet.
# A router that is down gives EHOSTUNREACH instead, which the wifi check handles.
_DRIVER_ERRORS = (-1, 12, 105)  # netif error, ENOMEM, ENOBUFS

_FAILURES_BEFORE_RESTART = 4
_MIN_FAILING_MS = 45000
_FIRST_RETRY_MS = 60000
_MAX_RETRY_MS = 900000

_failures = 0
_first_failure = 0
_restarts = 0
_next_restart = 0

# since boot, for /api/wifi/status and the bench
_restart_count = 0
_restart_error = None

# set by a restart until the join that follows it has been tidied up
_joining = False
_ip_before = None


def note_send_ok():
    """A packet went out: the radio is fine."""
    global _failures, _restarts
    if _restarts:
        Log.log(f"WIFI: sending again after {_restarts} radio restart(s)")
    _failures = 0
    _restarts = 0


def note_send_error(e):
    """A send failed. Only failures inside the radio driver count."""
    global _failures, _first_failure
    code = e.args[0] if e.args else None
    if code not in _DRIVER_ERRORS:
        return
    if _failures == 0:
        _first_failure = time.ticks_ms()
        if not _restarts:
            Log.log(f"WIFI: radio is not sending ({code}) {_radio_snapshot()}")
    _failures += 1


def _radio_snapshot():
    """What the radio says about itself at the moment sends start failing.

    The log is only read after a power cycle, so this line is the one record of
    the failure. Each value is asked for separately, because a chip that has
    stopped answering raises instead: "!" and the error then tell that apart
    from a chip that still answers but will not send.
    """
    import gc

    try:
        import network

        wlan = network.WLAN(network.STA_IF)
    except Exception as e:
        return f"snapshot failed: {e}"

    def probe(read):
        try:
            return read()
        except Exception as e:
            return f"!{e}"

    return "link={} joined={} rssi={} channel={} free={}".format(
        probe(wlan.status),
        probe(wlan.isconnected),
        probe(lambda: wlan.status("rssi")),
        probe(lambda: wlan.config("channel")),
        gc.mem_free() if hasattr(gc, "mem_free") else "?",
    )


def status():
    return {
        "failed_sends": _failures,
        "radio_restarts": _restarts,
        "radio_restart_count": _restart_count,
        "radio_restart_error": _restart_error,
    }


def restart_radio():
    """Power the wifi chip down and up and start joining the network again.

    Does not wait for the join: the driver finishes it in the background, and
    the periodic wifi check does a full reconnect if it has not.
    """
    global _restart_count, _restart_error, _joining, _ip_before
    import network

    _restart_count += 1
    _restart_error = None
    try:
        _ip_before = network.WLAN(network.STA_IF).ifconfig()[0]
    except Exception:
        _ip_before = None

    try:
        import discovery

        # sockets are remade on the next send or listen
        for name in ("send_sock", "recv_sock"):
            sock = getattr(discovery, name)
            setattr(discovery, name, None)
            if sock:
                sock.close()
    except Exception as e:
        print("WIFI: could not close discovery sockets:", e)

    try:
        wlan = network.WLAN(network.STA_IF)
        try:
            wlan.disconnect()
        except Exception:
            pass
        if hasattr(wlan, "deinit"):
            wlan.deinit()  # cuts power to the chip; active(True) starts it from cold
        else:
            wlan.active(False)
        time.sleep_ms(100)

        from SPI_DataStore import read_record

        credentials = read_record("configuration", 0)
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
        wlan.config(pm=0xA11140)  # disable power save; dozing radio drops packets
        wlan.connect(credentials["ssid"], credentials["password"])
        _joining = True
    except Exception as e:
        _restart_error = str(e) or type(e).__name__
        Log.log(f"WIFI: radio restart failed: {e}")


def _finish_join():
    """Once the radio has rejoined, do what a normal connect does afterwards."""
    global _joining
    import network

    wlan = network.WLAN(network.STA_IF)
    if not wlan.isconnected():
        return
    _joining = False

    # The periodic wifi check may have given up and raised a fault while the
    # radio was down. It returns early once the radio is joined, so nothing
    # else would clear that fault or put the LED back.
    try:
        from faults import ALL_WIFI, clear_fault, fault_is_raised

        if fault_is_raised(ALL_WIFI):
            clear_fault(ALL_WIFI)
        import Pico_Led

        Pico_Led.on()
    except Exception as e:
        print("WIFI: could not clear wifi faults:", e)

    ip = wlan.ifconfig()[0]
    if ip == _ip_before:
        return
    import displayMessage
    from SPI_DataStore import writeIP

    writeIP(ip)
    # Only remember the address. displayMessage.init() also writes it into the
    # machine's memory, which on System 9 is the high score area, and a game
    # may be in progress. The display's own refresh picks the new address up.
    displayMessage.localCopyIp = ip
    Log.log(f"WIFI: ip address is now {ip}")


def check():
    """Scheduled task: tidy up after a restart, and restart the radio once sends have failed for long enough."""
    global _failures, _restarts, _next_restart
    if _joining:
        try:
            _finish_join()
        except Exception as e:
            print("WIFI: could not finish the join:", e)
    if _failures < _FAILURES_BEFORE_RESTART:
        return
    now = time.ticks_ms()
    if time.ticks_diff(now, _first_failure) < _MIN_FAILING_MS:
        return
    if _restarts and time.ticks_diff(now, _next_restart) < 0:
        return

    _restarts += 1
    Log.log(f"WIFI: restarting radio, attempt {_restarts}, after {_failures} failed sends")
    # each attempt waits twice as long as the one before, up to 15 minutes
    wait = min(_FIRST_RETRY_MS << min(_restarts - 1, 8), _MAX_RETRY_MS)
    _next_restart = time.ticks_add(now, wait)
    _failures = 0
    restart_radio()
