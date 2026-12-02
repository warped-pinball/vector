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
            Log.log(f"WIFI: radio is not sending ({code})")
    _failures += 1


def status():
    return {"failed_sends": _failures, "radio_restarts": _restarts}


def restart_radio():
    """Power the wifi chip down and up and start joining the network again.

    Does not wait for the join: the driver finishes it in the background, and
    the periodic wifi check does a full reconnect if it has not.
    """
    import network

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
    except Exception as e:
        Log.log(f"WIFI: radio restart failed: {e}")


def check():
    """Scheduled task: restart the radio once sends have failed for long enough."""
    global _failures, _restarts, _next_restart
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
