import time

import faults
import ntptime
import uasyncio
from micropython import const
from ScoreTrack import (
    CheckForNewScores,
    check_for_machine_high_scores,
    initialize_leaderboard,
)
from Shadow_Ram_Definitions import SRAM_DATA_BASE, SRAM_DATA_LENGTH
from SPI_Store import write_16_fram

from . import logging

# from SPI_UpdateStore import initialize as sflash_initialize
# from SPI_UpdateStore import tick as sflash_tick


ntptime.host = "pool.ntp.org"  # Setting a specific NTP server


_routes = {}
catchall_handler = None
loop = uasyncio.get_event_loop()
monitor_count = 0


class Request:
    def __init__(self, method, uri, protocol):
        self.method = method
        self.protocol = protocol
        self.is_usb_transport = False
        self.client_ip = None  # dotted-quad of the requesting client (None over USB)
        self.data = {}
        self.raw_data = None  # Will hold the raw JSON body if present
        query_string_start = uri.find("?") if uri.find("?") != -1 else len(uri)
        self.path = uri[:query_string_start]

    def __str__(self):
        return "\n".join([f"request: {self.method} {self.path} {self.protocol}", f"headers: {self.headers}", f"data: {self.data}"])


class Response:
    def __init__(self, body, status=200, headers=None):
        if headers is None:
            headers = {}
        self.status = status
        self.headers = headers
        self.body = body

    def add_header(self, name, value):
        self.headers[name] = value

    def __str__(self):
        return f"""\
status: {self.status}
headers: {self.headers}
body: {self.body}"""


async def _parse_headers(reader):
    headers = {}
    while True:
        header_line = await reader.readline()
        if header_line == b"\r\n":  # crlf denotes body start
            break
        name, value = header_line.decode().strip().split(": ", 1)
        headers[name.lower()] = value
    return headers


# if the content type is application/json then parse the body
async def _parse_json_body(reader, headers):
    import json

    content_length_bytes = int(headers["content-length"])
    body = await reader.readexactly(content_length_bytes)
    body_str = body.decode()
    return body_str, json.loads(body_str)


# Time allowed for a client to deliver the request line, headers and body.
# Without a bound, a client that goes quiet mid-request (dropped WiFi packets,
# a sleeping phone, an unused browser preconnect) holds its socket/PCB forever.
_REQUEST_READ_TIMEOUT_MS = const(10000)
# Time allowed for each chunk of the response to drain to a slow/vanished client.
_RESPONSE_DRAIN_TIMEOUT_MS = const(10000)


async def _read_request(reader):
    """Read the request line, headers and JSON body. Returns None for an empty
    or malformed request line (e.g. a preconnect socket closed by the client)."""
    request_line = await reader.readline()
    if not request_line:
        return None
    try:
        method, uri, protocol = request_line.decode().split()
    except Exception as e:
        logging.error(e)
        return None

    request = Request(method, uri, protocol)

    # TODO make parsing json and headers lazy
    request.headers = await _parse_headers(reader)
    if "content-length" in request.headers and "content-type" in request.headers:
        if request.headers["content-type"].startswith("application/json"):
            raw_body, parsed_data = await _parse_json_body(reader, request.headers)
            request.raw_data = raw_body
            request.data = parsed_data

    return request


# Routes whose streamed response is real work (applying an update) rather
# than a transfer. That work must reach its end even when nobody is left
# reading the progress, or a WiFi blip leaves the job half done.
_finish_on_disconnect = set()


def finish_on_disconnect(path):
    _finish_on_disconnect.add(path)


async def _settle_abandoned_stream(path, body, writer):
    """The client is gone part way through a streamed response.

    MicroPython never runs a generator's pending finally/with blocks when it
    is simply dropped, so do one of two things on purpose: run the generator
    to its end (routes in _finish_on_disconnect), or close it so its cleanup
    runs now.
    """
    if path in _finish_on_disconnect:
        # give the dead socket back first, the rest of the job may need the memory.
        # The stream only lets go of it in wait_closed(), close() alone is not enough.
        try:
            writer.close()
            await uasyncio.wait_for_ms(writer.wait_closed(), _RESPONSE_DRAIN_TIMEOUT_MS)
        except Exception:
            pass
        logging.info(f"Client left {path}, finishing without it")
        try:
            for _ in body:
                await uasyncio.sleep_ms(0)
        except Exception as e:
            logging.error(f"{path} failed after the client left: {e}")
        return

    try:
        body.close()
    except Exception as e:
        logging.error(f"Cleanup after truncated {path} failed: {e}")


# handle an incoming request to the web server
async def _handle_request(reader, writer):
    """Answer one connection.

    uasyncio's accept loop holds on to this task until the next connection comes
    in.  Doing the work in a coroutine of its own lets the request and the reply
    (several KB for some routes) go as soon as the reply is sent.
    """
    await _serve_request(reader, writer)


async def _serve_request(reader, writer):
    request = None
    try:
        response = None

        request_start_time = time.ticks_ms()

        try:
            request = await uasyncio.wait_for_ms(_read_request(reader), _REQUEST_READ_TIMEOUT_MS)
        except uasyncio.TimeoutError:
            # usually a connection the browser opened ahead of time and never used
            logging.info("Request not received in time, closing the connection")
            return
        if request is None:
            return

        try:
            peername = writer.get_extra_info("peername")
            if peername:
                request.client_ip = peername[0]
        except Exception:
            pass  # no peer info available; leave client_ip as None

        handler = catchall_handler
        try:
            handler = _routes[request.path]
        except KeyError:
            logging.info(f"Route not found: {request.path}")

        response = handler(request)

        # if shorthand body generator only notation used then convert to tuple
        if type(response).__name__ == "generator":
            response = (response,)

        # if shorthand body text only notation used then convert to tuple
        if isinstance(response, str):
            response = (response,)

        # if shorthand tuple notation used then build full response object
        if isinstance(response, tuple):
            body = response[0]
            status = response[1] if len(response) >= 2 else 200
            headers = response[2] if len(response) >= 3 else {"Content-Type": "text/html"}

            # Handle legacy single content type as a string
            if isinstance(headers, str):
                headers = {"Content-Type": headers}

            response = Response(body, status=status)

            # Add all headers
            for key, value in headers.items():
                response.add_header(key, value)

            if hasattr(body, "__len__"):
                response.add_header("Content-Length", len(body))

        # write status line
        writer.write(f"HTTP/1.1 {response.status} {response.status}\r\n".encode("ascii"))

        # write headers
        for key, value in response.headers.items():
            writer.write(f"{key}: {value}\r\n".encode("ascii"))

        # blank line to denote end of headers
        writer.write("\r\n".encode("ascii"))

        if type(response.body).__name__ == "generator":
            # generator
            try:
                for chunk in response.body:
                    # an empty chunk sends nothing: the drain still gives other tasks a turn
                    if chunk:
                        writer.write(chunk)
                    await uasyncio.wait_for_ms(writer.drain(), _RESPONSE_DRAIN_TIMEOUT_MS)
            except Exception as e:
                # Connection dropped mid-stream (e.g. WiFi/power blip). Log
                # the path so truncated asset transfers are identifiable,
                # then re-raise; the finally below still closes the socket.
                logging.error(f"Truncated streamed response for {request.path}: {e}")
                await _settle_abandoned_stream(request.path, response.body, writer)
                raise
        else:
            # string/bytes
            writer.write(response.body)
            await uasyncio.wait_for_ms(writer.drain(), _RESPONSE_DRAIN_TIMEOUT_MS)

        processing_time = time.ticks_ms() - request_start_time
        logging.info(f"> {request.method} {request.path} ({response.status}) [{processing_time}ms]")
    except Exception as e:
        # last line of defense to keep server from crashing
        # some exceptions (e.g. TimeoutError) have no message, so name the type and path
        path = request.path if request else "?"
        logging.error(f"Error handling request {path}: {type(e).__name__} {e}")
    finally:
        # Always close the writer on every path (empty/malformed request, read
        # timeout, handler exception, mid-stream drop) so we don't leak the
        # client socket/PCB.
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


# adds a new route to the routing table
def add_route(path, handler):
    global _routes
    if path in _routes:
        raise ValueError(f"Route already exists: {path}")
    _routes[path] = handler


def set_callback(handler):
    global catchall_handler
    catchall_handler = handler


def redirect(url, status=301):
    return Response("", status, {"Location": url})


# Function to update time from NTP server with retry mechanism
def update_time(retry=1):
    attempt = 0
    print("Server: Date Update")
    while attempt <= retry:
        try:
            ntptime.settime()  # This updates the RTC based on NTP server time
            print("   Date update ok")
            return
        except Exception as e:
            print("   Failed to update date:", e)
            attempt += 1
            time.sleep(0.2)
    print("   Failed to update date after several attempts.")


def initialize_timedate():
    from machine import RTC

    rtc = RTC()

    # Set the year to a known-invalid sentinel so we can reliably detect whether
    # the NTP update succeeded, even if the clock was only slightly off beforehand.
    _, month, day, weekday, hour, minute, second, subsecond = rtc.datetime()
    rtc.datetime((2020, month, day, weekday, hour, minute, second, subsecond))

    update_time(1)

    year, month, day, _, _, _, _, _ = rtc.datetime()
    print("   Current UTC Date (Y/M/D): ", year, month, day)

    if year == 2020:
        print("   NTP sync failed, will retry.")
        schedule(initialize_timedate, 25000)


MemIndex = 0
poll_counter = 0


def copy_to_fram():
    global MemIndex
    write_16_fram(SRAM_DATA_BASE + MemIndex, MemIndex)
    MemIndex += 16
    if MemIndex >= SRAM_DATA_LENGTH:
        MemIndex = 0
        print("FRAM: cycle complete")
        faults.toggle_board_LED()


_scheduled_tasks = []

# Use this to stop the schedule temporarily
_halt_schedule = False


def restart_schedule():
    for t in _scheduled_tasks:
        # t[2] is next_run, t[3] is phase
        t[2] = time.ticks_add(time.ticks_ms(), t[3])


def schedule(func, phase_ms, frequency_ms=None, log=None):
    # Order: [func, freq, next_run, phase, log].  A list, so next_run is set in
    # place: a new entry for every run would land all over the free memory, and
    # split the piece a TLS handshake needs.
    _scheduled_tasks.append([func, frequency_ms, time.ticks_add(time.ticks_ms(), phase_ms), phase_ms, log])


def unschedule(func):
    global _scheduled_tasks
    _scheduled_tasks = [t for t in _scheduled_tasks if t[0] != func]


def unschedule_by_name(name):
    """Remove scheduled tasks whose function __name__ matches *name*.

    Lets callers unschedule closures (which are new objects on every
    creation) without keeping a reference to them anywhere.
    """
    global _scheduled_tasks
    _scheduled_tasks = [t for t in _scheduled_tasks if getattr(t[0], "__name__", None) != name]


async def run_scheduled():
    global _halt_schedule
    while True:
        # default to 1 second in the future
        next_wake = time.ticks_add(time.ticks_ms(), 1000)
        for t in _scheduled_tasks:
            if time.ticks_diff(time.ticks_ms(), t[2]) >= 0:  # t[2] is next_run
                if t[4] is not None:  # t[4] is log
                    print(t[4])

                # run the task
                try:
                    # Uncomment the two lines below to print the time taken to run each task
                    # start_time = time.ticks_ms()
                    t[0]()  # t[0] is func
                    # print(f"Task {t[0].__name__} took {time.ticks_diff(time.ticks_ms(), start_time)}ms")
                except Exception as e:
                    # the task's name and the kind of error, not "<function x at 0x...> -1"
                    logging.error(f"Error running scheduled task: {getattr(t[0], '__name__', t[0])}: {type(e).__name__} {e}")

                # reschedule or remove tasks
                if t[1] is None:  # t[1] is freq
                    _scheduled_tasks.remove(t)
                else:
                    t[2] = time.ticks_add(t[2], t[1])

            # track next wake up time
            if time.ticks_diff(next_wake, t[2]) > 0:  # t[2] is next_run
                next_wake = t[2]

        delay = time.ticks_diff(next_wake, time.ticks_ms())
        if delay > 0:  # only sleep if we have time to sleep
            await uasyncio.sleep_ms(delay)

        while _halt_schedule:
            await uasyncio.sleep_ms(1000)


# TODO option to resume/start without boot up tasks
def create_schedule(ap_mode: bool = False):
    from resource import go as resource_go

    from backend import connect_to_wifi
    from discovery import broadcast_hello, listen, ping_random_peer
    from displayMessage import refresh
    from faults import ALL_HDWR, fault_is_raised
    from GameStatus import poll_fast
    from origin import push_reset
    from usb_comms import usb_request_handler
    from webhook_gate import push_webhook_boot

    #
    # one time tasks
    #
    # set the display message
    schedule(refresh, 30000)

    # initialize the leader board right away
    schedule(initialize_leaderboard, 600, log="Server: Initialize Leader Board")

    # check for scores in the machine  (picks up deafults after reboot)
    schedule(check_for_machine_high_scores, 9500, log="Server: Power up machine score check")

    # print out memory usage
    schedule(resource_go, 5000, 10000)

    #
    # reoccuring tasks
    #
    # check for new USB requests every 0.1 second
    schedule(usb_request_handler, 1000, 100)

    # update the game status every 0.25 second
    schedule(poll_fast, 15000, 250)

    # start checking scores every 5 seconds 15 seconds after boot
    schedule(CheckForNewScores, 15000, 5000)

    # only if there are no hardware faults
    if not fault_is_raised(ALL_HDWR):
        # copy ram values to fram every 0.1 seconds
        schedule(copy_to_fram, 0, 100)

    # non AP mode only tasks
    if not ap_mode:
        # announce our presence once after boot
        schedule(broadcast_hello, 10000)

        # push reset message once after boot
        schedule(push_reset, 11000)
        schedule(push_webhook_boot, 11000)

        # listen for others every 1.5 seconds
        schedule(listen, 10500, 1500)

        # ping peers to detect offline devices every 15 seconds
        schedule(ping_random_peer, 12000, 15000)

        # reconnect to wifi occasionally
        schedule(connect_to_wifi, 0, 120000, log="Server: Check Wifi")

        # restart the radio if it is joined but has stopped sending
        from wifi_health import check as wifi_health_check

        schedule(wifi_health_check, 20000, 15000)

    restart_schedule()


def run(ap_mode: bool, host="0.0.0.0", port=80):
    logging.info("> starting web server on port {}".format(port))
    loop.create_task(uasyncio.start_server(_handle_request, host, port, backlog=5))
    create_schedule(ap_mode)
    loop.create_task(run_scheduled())
    print("Server: Loop Forever")
    loop.run_forever()
    from faults import SFTW02, raise_fault

    raise_fault(SFTW02)


def stop():
    loop.stop()


def close():
    loop.close()
