#!/usr/bin/env python3
"""Shared bench plumbing for the hardware-in-the-loop harnesses.

Everything here is about *getting a board into a known state and talking to
it*: enumerating what is attached, deciding what each board should be flashed
with, building and flashing it, and waiting for the firmware to come up on the
other side of a reset.

The assertions live in the harnesses that import this:

  flash_and_check.py  - one flash per board, then a broad API health check
  config_matrix.py    - one flash per board, then every game config in turn

Nothing in here asserts anything about firmware behaviour, so a change to what
a harness checks does not belong in this file.
"""

import concurrent.futures
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "dev"))

sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan  # noqa: E402
import serial  # noqa: E402  (ships with mpremote)
from usb_coms_demo import UsbApiClient  # noqa: E402,F401  (re-exported by this module)

# A bare bench board has nothing driving the game bus, so this one is correct
# and expected rather than a regression.
EXPECTED_FAULTS = {"HDWR02"}

# Floating data lines can trip the >250-transition check in main.py and send
# the board down the safe_mode path, where the game config is never loaded.
# Warned about rather than failed, but it invalidates the config assertions.
BENCH_WARN_FAULTS = {"HDWR01"}

# Config key is the config filename without .json (dev/build.py:253).
DEFAULT_GAMENAME = {
    "sys11": "GenericSystem11_",
    "wpc": "Generic_WPC",
    "data_east": "GenericDE_",
    "em": "EM_machine_",
    "classic": "Generic_",
    "whitestar": "GenericWS_",
}

# Boot is slow and variable, so we watch the console for the firmware saying
# it is ready rather than guessing at a delay.
#
# "Server: Loop Forever" is the correct marker and the only one: phew prints
# it immediately before loop.run_forever() (phew/server.py:381). The earlier
# "> starting web server on port 80" line is NOT a ready signal - it is
# printed before start_server is even scheduled, let alone bound, so matching
# it returns while the socket is still closed. backend.go() has already run
# connect_to_wifi() by this point, so the marker covers both transports.
READY_MARKER = "Server: Loop Forever"

# The other way a boot can end. If the application raises, MicroPython prints a
# traceback and drops to the REPL - and then nothing is ever going to print the
# ready marker, so waiting out the timeout only delays a failure we can already
# describe. These lines appear when, and only when, the program has exited:
# main.py never returns on a healthy board.
#
# Watching for this is what turns "never reported its web server within 90s"
# into the traceback that actually explains the boot.
CRASH_MARKERS = ('Type "help()" for more information.', ">>>")

# Ignore a crash marker in the first moments after opening the port: it can be
# residue from whatever REPL session issued the reset, rather than this boot.
CRASH_MARKER_GRACE = 3

# The marker is printed just *before* run_forever(), so give the event loop a
# moment to actually accept the listening socket. http_get's retries cover any
# remainder.
SERVER_SETTLE_SECONDS = 2

# A repair mid-run is bounded well below the workflow's per-stage caps: the
# rungs it can reach are a drain and a power cycle, neither of which
# is slow. The 600s in recover.py exists for the reflash, which this never runs.
REPAIR_TIMEOUT = 180

# Measured across 70 boots on the bench: 11.8s min, 15.5s mean, 25.6s max. The
# flash harness keeps 150s; the matrix runs a tighter one (see
# config_matrix.MATRIX_BOOT_TIMEOUT) because it pays the timeout per config.
BOOT_TIMEOUT = 150
# A reset takes the port away for a second or two. Gone this long, the board
# has dropped off USB, and waiting out the boot timeout only delays recovery.
PORT_GONE_SECONDS = 10
HTTP_TIMEOUT = 10


class CheckFailure(Exception):
    pass


class BoardGone(CheckFailure):
    """The board's serial port left USB and stayed away."""


class BootCrash(CheckFailure):
    """The firmware raised on the way up and dropped to the REPL."""

    def __init__(self, message, transcript=None):
        super().__init__(message)
        self.transcript = transcript or []


# Output goes through _emit so that work running on several boards at once
# (each_board_at_once) can keep each board's lines together.
_output = threading.local()


def _emit(text):
    buffer = getattr(_output, "buffer", None)
    if buffer is None:
        print(text, flush=True)
    else:
        buffer.append(text)


def log(msg):
    _emit(msg)


def _append_summary(line):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a") as handle:
            handle.write(line.replace("::warning::", "WARNING: ").replace("::error::", "ERROR: ") + "\n")
    except OSError:
        pass


def summary(line):
    """Put a line in the Actions job summary as well as the log.

    Job summaries are stored separately from the log archive, and two bench
    runs proved why that matters: the runner died mid-job, never uploaded its
    logs, and every finding went with them. Written incrementally rather than
    at the end for the same reason.
    """
    log(line)
    _append_summary(line)


def summary_once(marker, lines):
    """Log `lines`, and add them to the summary unless `marker` is there already."""
    for line in lines:
        log(line)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        try:
            if marker in Path(path).read_text():
                return
        except OSError:
            pass
    for line in lines:
        _append_summary(line)


def as_block(text):
    """A multi-line string as preformatted summary lines."""
    return ["", "```", *text.splitlines(), "```"]


_TIMINGS = []


def group(title):
    _output.group = (title, time.monotonic())
    _emit(f"::group::{title}")


def endgroup():
    current = getattr(_output, "group", None)
    if current:
        title, started = current
        elapsed = time.monotonic() - started
        _TIMINGS.append((title, elapsed))
        _emit(f"  [{elapsed:.1f}s]")
        _output.group = None
    _emit("::endgroup::")


def each_board_at_once(boards, work):
    """Run work(board) for every board at the same time, one thread each.

    The boards are independent devices and nearly all of a check is waiting
    on one of them, so a stage costs what its slowest board costs instead of
    the sum. Each board's log is held back and printed in one piece when that
    board finishes. Returns {port: exception} for the boards whose work
    raised; the caller decides what a failure means.

    Threads, so `work` must not use time_limit (SIGALRM reaches only the main
    thread). The config matrix needs it and runs a process per board instead.
    """
    if len(boards) < 2:
        errors = {}
        for board in boards:
            try:
                work(board)
            except Exception as exc:  # noqa: BLE001 - reported per board by the caller
                errors[board["port"]] = exc
        return errors

    def run(board):
        _output.buffer = []
        try:
            work(board)
            return None, _output.buffer
        except Exception as exc:  # noqa: BLE001 - reported per board by the caller
            return exc, _output.buffer

    errors = {}
    log(f"checking {len(boards)} boards at once: {', '.join(b['target'] for b in boards)}. Each board's log follows when it finishes.")
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(boards)) as pool:
        futures = {pool.submit(run, board): board for board in boards}
        for future in concurrent.futures.as_completed(futures):
            error, lines = future.result()
            if lines:
                print("\n".join(lines), flush=True)
            if error is not None:
                errors[futures[future]["port"]] = error
    return errors


# --------------------------------------------------------------------------
# 1. inventory
# --------------------------------------------------------------------------


VENV_PYTHON = sys.executable


def ensure_tools_on_path():
    """Put the bench venv's bin dir on PATH and pick the interpreter to use.

    Sets VENV_PYTHON, which build() and flash() shell out to, and returns it.
    """
    candidates = []
    if os.environ.get("VECTOR_HIL_VENV"):
        candidates.append(Path(os.environ["VECTOR_HIL_VENV"]) / "bin")
    candidates.append(Path(sys.executable).parent)
    candidates.append(REPO_ROOT / ".venv" / "bin")

    global VENV_PYTHON

    for bindir in candidates:
        if (bindir / "mpremote").exists():
            os.environ["PATH"] = f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"
            python = bindir / "python"
            VENV_PYTHON = str(python) if python.exists() else sys.executable
            return VENV_PYTHON

    if shutil.which("mpremote"):
        VENV_PYTHON = sys.executable
        return VENV_PYTHON

    raise CheckFailure(
        "mpremote not found. Run with the bench venv, e.g.\n"
        f'  cd {REPO_ROOT} && PATH="$PWD/.venv/bin:$PATH" .venv/bin/python dev/hil/<harness>.py ...\n'
        "(VECTOR_HIL_VENV is exported by the runner service, so it is not set in a login shell.)"
    )


def mpremote(*args, timeout=60):
    return subprocess.run(["mpremote", *args], capture_output=True, text=True, timeout=timeout)


SERIAL_BY_ID = Path("/dev/serial/by-id")


def stable_port(port):
    """The board's /dev/serial/by-id path, or `port` if it has none."""
    try:
        target = os.path.realpath(port)
        for link in SERIAL_BY_ID.iterdir():
            if os.path.realpath(link) == target:
                return str(link)
    except OSError:
        pass
    return port


def is_usb_serial(devs_line):
    """True when a `mpremote devs` line is a USB serial device."""
    fields = devs_line.split()
    return len(fields) >= 3 and fields[2] != "0000:0000"


def list_port_serials():
    """[(port, usb serial)] for every USB serial device `mpremote devs` reports."""
    result = mpremote("devs", timeout=30)
    if result.returncode != 0:
        raise CheckFailure(f"`mpremote devs` failed: {result.stderr.strip()}")
    ports = []
    for line in result.stdout.strip().splitlines():
        if is_usb_serial(line):
            fields = line.split()
            ports.append((stable_port(fields[0]), fields[1]))
    return ports


def list_ports():
    return [port for port, _ in list_port_serials()]


# How long inventory waits for a mapped board that is not on serial yet.
BOARD_SETTLE_TIMEOUT = 20


def settled_ports(board_map=None, timeout=BOARD_SETTLE_TIMEOUT):
    """list_ports(), after giving every mapped board a moment to re-enumerate."""
    if not board_map:
        return list_ports()
    ports = list_port_serials()
    deadline = time.monotonic() + timeout
    while True:
        missing = set(board_map) - {serial for _, serial in ports}
        if not missing or time.monotonic() >= deadline:
            return [port for port, _ in ports]
        time.sleep(1)
        ports = list_port_serials()


# --------------------------------------------------------------------------
# Boards in the ROM bootloader
# --------------------------------------------------------------------------
#
# A board in BOOTSEL/UF2 mode is not a serial device at all: the RP2040 ROM
# bootloader enumerates as USB mass storage, so `mpremote devs` shows nothing
# and every serial-based question about it - chip id, running system, is it
# alive - has no answer. A whole bench in that state reported "no boards found
# - check the USB hub and power" while `lsusb` listed all three, which is the
# most misleading thing the harness has ever said: the boards were fine, and
# one UF2 each away from working.
#
# They can still be identified. The bootrom publishes the board's unique id as
# the USB serial number, which is the same id `machine.unique_id()` returns
# once MicroPython is running, so VECTOR_HIL_BOARD_MAP covers a board in this
# state exactly as it covers a running one.

BOOTSEL_VID = "2e8a"  # Raspberry Pi
BOOTSEL_PIDS = {"0003": "RP2040", "000f": "RP2350"}  # "RP2 Boot"
RUNNING_PID = "0005"  # MicroPython "Board in FS mode" - a normal, working board

USB_DEVICES = Path("/sys/bus/usb/devices")


def bootsel_boards():
    """Boards sitting in the ROM bootloader, from sysfs."""
    boards = []
    for device in sorted(USB_DEVICES.glob("*")):
        try:
            vendor = (device / "idVendor").read_text().strip().lower()
            product = (device / "idProduct").read_text().strip().lower()
        except OSError:
            # Interfaces (1-1:1.0) and the like have no ids. Not devices.
            continue
        if vendor != BOOTSEL_VID or product not in BOOTSEL_PIDS:
            continue
        try:
            chip_id = (device / "serial").read_text().strip().lower() or None
        except OSError:
            chip_id = None
        boards.append(
            {
                "port": None,
                "chip_id": chip_id,
                "system": None,
                "version": None,
                "responsive": False,
                "bootsel": True,
                "processor": BOOTSEL_PIDS[product],
                "usb_device": device,
            }
        )
    return boards


CHIP_ID_SNIPPET = "from machine import unique_id;from binascii import hexlify;print(hexlify(unique_id()).decode())"


def _ask_board(port, snippet, timeout=30):
    """Run a snippet on a board, treating a hung board as an answer of its own."""
    try:
        return mpremote("connect", port, "exec", snippet, timeout=timeout)
    except subprocess.TimeoutExpired:
        log(f"    {port} did not answer in {timeout}s; draining its console and retrying once")
        drain_port(port)

    try:
        return mpremote("connect", port, "exec", snippet, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


def probe(port):
    """Return {port, chip_id, system, version, responsive} for one board.

    chip_id comes from the RP2040 itself so it survives any firmware state;
    system/version come from the flashed firmware and may be missing if the
    board is unflashed or broken. `responsive` is False for a board that never
    answered at all - the caller decides what to do about it, but the survey
    itself always completes.
    """
    board = {"port": port, "chip_id": None, "system": None, "version": None, "responsive": True}

    chip = _ask_board(port, CHIP_ID_SNIPPET)
    if chip is None:
        board["responsive"] = False
        return board
    if chip.returncode == 0:
        board["chip_id"] = chip.stdout.strip()

    info = _ask_board(port, "import systemConfig;print(systemConfig.vectorSystem, systemConfig.SystemVersion)")
    if info is not None and info.returncode == 0 and info.stdout.strip():
        parts = info.stdout.split()
        board["system"] = parts[0]
        if len(parts) > 1:
            board["version"] = parts[1]

    return board


def _recover_module():
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)

    import recover

    return recover


def repair_board(port, target=None, allow_reflash=False, step_timeout=REPAIR_TIMEOUT):
    """Run the recovery ladder against one board, in-process."""
    recover = _recover_module()

    options = SimpleNamespace(
        reflash=allow_reflash,
        no_power_cycle=False,
        force_bootsel=False,
        step_timeout=step_timeout,
        cache_dir=REPO_ROOT / "build" / "hil",
    )
    return recover.recover(port, target, options)


def repair_unresponsive(boards, board_map=None):
    """Give every board that did not answer one pass of the cheap rungs."""
    dead = [b for b in boards if not b.get("responsive", True)]
    if not dead:
        return boards

    group(f"Repair {len(dead)} board(s) that did not answer")
    for b in dead:
        # A wedged board cannot tell us its chip id, so there is no target to
        # look up - which is fine, because the rungs that need one are the
        # rungs this deliberately does not run.
        method = repair_board(b["port"], (board_map or {}).get(b.get("chip_id")))
        if not method:
            log(f"::warning::{b['port']} is still not answering after the cheap recovery rungs")
            continue
        log(f"{b['port']} came back after {method} - probing it again")
        b.update(probe(b["port"]))
    endgroup()
    return boards


def inventory(board_map=None, repair=True):
    """Survey the bench: every board on serial, plus any stuck in BOOTSEL."""
    ports = settled_ports(board_map)
    if repair and board_map:
        # A board can drop off USB between stages, not only before the first.
        back, _ = _recover_module().revive_missing(board_map)
        if back:
            ports = settled_ports(board_map)
    boards = [probe(port) for port in ports]
    if repair:
        boards = repair_unresponsive(boards, board_map)
    stranded = bootsel_boards()

    log(f"{'port':16} {'chip id':18} {'running':12} version")
    for b in boards:
        if not b.get("responsive", True):
            log(f"{b['port']:16} {'NOT ANSWERING':18} {'-':12} -")
            continue
        log(f"{b['port']:16} {b['chip_id'] or '?':18} {b['system'] or '(none)':12} {b['version'] or '-'}")
    for b in stranded:
        log(f"{'(BOOTSEL)':16} {b['chip_id'] or '?':18} {'bootloader':12} {b['processor']} ROM")

    if not boards:
        raise CheckFailure(no_boards_message(stranded))
    if stranded:
        log(f"::warning::{len(stranded)} board(s) are in BOOTSEL/UF2 mode and were not surveyed - the rescue stage puts firmware back on them, and reports here when it cannot")
    return boards


def usb_devices():
    """Every USB device sysfs knows about - the harness's own `lsusb`."""
    devices = []
    for device in sorted(USB_DEVICES.glob("*")):
        try:
            vendor = (device / "idVendor").read_text().strip().lower()
            product = (device / "idProduct").read_text().strip().lower()
        except OSError:
            continue
        if not vendor or not product:
            continue

        def attribute(name):
            try:
                return (device / name).read_text().strip()
            except OSError:
                return ""

        devices.append(
            {
                "path": device.name,
                "id": f"{vendor}:{product}",
                "name": " ".join(filter(None, (attribute("manufacturer"), attribute("product")))) or "(no product string)",
                "serial": attribute("serial"),
            }
        )
    return devices


def usb_bus_report():
    """The USB bus as sysfs sees it, for a log that has to explain an empty bench."""
    devices = usb_devices()
    if not devices:
        return [
            "Nothing at all is on the USB bus (" + str(USB_DEVICES) + " lists no devices),",
            "which is a host-side answer rather than a board-side one: the hub is unplugged,",
            "unpowered, or this process cannot read sysfs.",
        ]

    lines = ["What is on the USB bus, as sysfs sees it:", ""]
    for device in devices:
        lines.append(f"  {device['path']:12} {device['id']:10} {device['name']}" + (f"  serial {device['serial']}" if device["serial"] else ""))

    # Say what each Raspberry Pi device *is*, rather than lumping them together.
    # The first version called every 2e8a device unrecognised, which produced a
    # flatly self-contradictory report on the bench: it listed a 2e8a:000f
    # bootloader and then said none of the devices was "a bootloader this
    # harness recognises (2e8a:0003, 2e8a:000f)".
    running = [d for d in devices if d["id"] == f"{BOOTSEL_VID}:{RUNNING_PID}"]
    bootloaders = [d for d in devices if d["id"].split(":")[1] in BOOTSEL_PIDS and d["id"].startswith(BOOTSEL_VID + ":")]
    strangers = [d for d in devices if d["id"].startswith(BOOTSEL_VID + ":") and d not in running and d not in bootloaders]

    if running or bootloaders or strangers:
        lines.append("")
        lines.append("Raspberry Pi devices on the bus:")
    if running:
        lines.append(f"  {len(running)} running MicroPython - these are the boards that appear as serial ports")
    for device in bootloaders:
        lines.append(f"  1 in the ROM bootloader: {device['serial'] or '?'} ({device['id']})")
    if bootloaders:
        lines += [
            "    A board here is the rescue stage's job, not a missing board: it is attached and",
            "    one UF2 away from working. If it is still in this state, the rescue ran and could",
            "    not finish - its output above says where it stopped.",
        ]
    for device in strangers:
        lines.append(f"  1 in a mode this harness does not handle: {device['id']} - that id is the thing to chase")
    return lines


def no_boards_message(stranded=None):
    """Why the bench looks empty, told apart from a bench that is not there."""
    stranded = bootsel_boards() if stranded is None else stranded
    if not stranded:
        return "\n".join(
            [
                "no boards found: nothing on serial, and nothing in the ROM bootloader either.",
                "",
                *usb_bus_report(),
            ]
        )
    ids = ", ".join(b["chip_id"] or "?" for b in stranded)
    return (
        f"no board is on serial, but {len(stranded)} are in the ROM bootloader (BOOTSEL/UF2 mode): {ids}.\n"
        "They are attached and healthy - they are just running the bootloader instead of firmware,\n"
        "which is what a UF2 flash that did not finish leaves behind. dev/hil/recover.py flashes them\n"
        "back; if it already ran, its output above says what stopped it."
    )


IDENTIFY_SNIPPET = """
import machine, time
try:
    import BoardLED as L
    L.startUp()
except Exception:
    L = None
led = machine.Pin("LED", machine.Pin.OUT)
for i in range({blinks}):
    led.on()
    if L:
        L.ledColor(L.BLUE)
    time.sleep(0.25)
    led.off()
    if L:
        L.ledColor(L.BLACK)
    time.sleep(0.25)
"""


def identify(boards, seconds=8):
    """Blink each board in turn so a human can tell which is which."""
    log(f"Blinking each board for ~{seconds}s. Watch the bench and note the order.")
    log("")
    for index, board in enumerate(boards, 1):
        log(f"  [{index}/{len(boards)}] BLINKING NOW: {board['port']}  chip {board['chip_id']}")
        result = mpremote(
            "connect",
            board["port"],
            "exec",
            IDENTIFY_SNIPPET.format(blinks=int(seconds / 0.5)),
            timeout=seconds + 30,
        )
        if result.returncode != 0:
            log(f"        could not blink this board: {result.stderr.strip()}")
        else:
            log("        done")
    log("")
    log("Now map what you saw to the chip ids:")
    log(board_map_instructions(boards, parse_board_map(os.environ.get("VECTOR_HIL_BOARD_MAP"))))


# --------------------------------------------------------------------------
# 2. resolve
# --------------------------------------------------------------------------


def board_map_instructions(boards, board_map=None):
    """How to write or amend VECTOR_HIL_BOARD_MAP for this bench."""
    board_map = board_map or {}

    def wanted(chip_id):
        """What this board's entry should say - never what a broken one says."""
        target = board_map.get(chip_id)
        if target in bench_targets():
            return target
        suggestion = suggest_target(target)
        return suggestion if suggestion in bench_targets() else "<target>"

    # A board whose chip id could not be read cannot be mapped at all - there
    # is nothing to key the entry on. Leaving it in produced a suggestion of
    # `None=<target>` on the bench, which is a broken value presented as the
    # fix. It is named separately instead, with what to do about it.
    nameless = [b for b in boards if not b.get("chip_id")]
    identified = [b for b in boards if b.get("chip_id")]
    suggested = ",".join(f"{b['chip_id']}={wanted(b['chip_id'])}" for b in identified)
    lines = [
        "",
        "VECTOR_HIL_BOARD_MAP pins each board to the system it is wired to, by RP2040",
        "chip id (stable across reflashing). Every board on the bench must appear in it.",
        "",
        "  format:  <chip id>=<target>,<chip id>=<target>",
        "  targets: " + ", ".join(bench_targets()),
        "",
    ]
    if nameless:
        lines += [
            "  " + ", ".join(b.get("port") or "(BOOTSEL)" for b in nameless) + " did not report a chip id, so it cannot be",
            "  mapped yet - an entry needs an id to key on. A board that enumerates but will not say",
            "  who it is has usually been left mid-flash; recover it first, then map the id it reports.",
            "",
        ]
    unusable = [target for target in buildable_targets() if target not in bench_targets()]
    if unusable:
        lines += [
            "This checkout also builds " + ", ".join(unusable) + ", which the bench cannot drive:",
            "those targets have no game configs to boot against yet. A board running one of them",
            "cannot be mapped to it - and mapping it to a different system would flash the wrong",
            "firmware to real hardware.",
            "",
        ]
    if board_map:
        lines += ["current map:"] + [f"  {chip}={target}" for chip, target in sorted(board_map.items())] + [""]
    lines += [
        "Fill in the target for each board and set the whole line - it replaces the old",
        "value, so keep the entries that were already right:",
        "",
        "  VECTOR_HIL_BOARD_MAP=" + suggested,
        "",
        "On the bench host (the map is runner environment, not repo config):",
        "",
        "  # drop any existing entry, then append the new one",
        "  sed -i '/^VECTOR_HIL_BOARD_MAP=/d' ~/actions-runner/.env",
        "  echo 'VECTOR_HIL_BOARD_MAP=" + suggested + "' >> ~/actions-runner/.env",
        "  cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start",
        "",
        "The service only reads .env at start, so the restart is required.",
        "",
        "Not sure which physical board is which chip id? Blink them in turn:",
        "",
        "  cd ~/vector && .venv/bin/python dev/hil/flash_and_check.py --identify",
        "",
        "A board in BOOTSEL cannot blink, and the id above is the one its ROM",
        "bootloader publishes. That is the same unique id MicroPython reports.",
        "",
        "See dev/hil/RUNNER_SETUP.md for the full walkthrough.",
    ]
    return "\n".join(lines)


def parse_board_map(raw):
    """Parse VECTOR_HIL_BOARD_MAP: 'chipid=target,chipid=target'."""
    mapping = {}
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        if "=" not in entry:
            raise CheckFailure(f"bad VECTOR_HIL_BOARD_MAP entry {entry!r}, expected chipid=target")
        chip, target = entry.split("=", 1)
        mapping[chip.strip()] = target.strip()
    return mapping


def report_unknown_boards(unmapped, boards, board_map):
    """Say which boards the map does not cover, and how to add them."""
    described = ", ".join(f"{b.get('port') or '(BOOTSEL)'} {b['chip_id'] or '?'}" for b in unmapped)
    summary_once(
        described,
        [
            "",
            "### Unrecognised board" + ("s" if len(unmapped) > 1 else ""),
            "",
            f"`VECTOR_HIL_BOARD_MAP` does not cover: **{described}**",
            *as_block(board_map_instructions(boards, board_map)),
        ],
    )
    return "VECTOR_HIL_BOARD_MAP is set but does not cover: " + described


def resolve_targets(boards, board_map):
    """Decide the target for each board, refusing to guess when it matters."""
    dead = [b for b in boards if not b.get("responsive", True)]
    if dead:
        raise CheckFailure(
            "not answering: " + ", ".join(b["port"] for b in dead) + ".\nA board that will not talk cannot be identified, so it cannot be safely flashed.\n"
            "The cheap recovery rungs have already been tried on it. dev/hil/recover.py run by hand\n"
            "can also reflash it over the ROM bootloader, which this will not do on its own: that is\n"
            "destructive and would leave the board running firmware other than the build under test."
        )

    if board_map:
        unmapped = [b for b in boards if b["chip_id"] not in board_map]
        if unmapped:
            raise CheckFailure(report_unknown_boards(unmapped, boards, board_map))
        for b in boards:
            b["target"] = board_map[b["chip_id"]]
        check_targets(boards, board_map)
        log("targets from VECTOR_HIL_BOARD_MAP")
        return boards

    missing = [b for b in boards if not b["system"]]
    if missing:
        raise CheckFailure("cannot identify " + ", ".join(b["port"] for b in missing) + " - firmware did not report a system. Set VECTOR_HIL_BOARD_MAP.\n" + board_map_instructions(boards, board_map))

    systems = [b["system"] for b in boards]
    duplicates = {s for s in systems if systems.count(s) > 1}
    if duplicates:
        raise CheckFailure(
            "refusing to flash from autodetection: " + ", ".join(sorted(duplicates)) + " is reported by more than one board.\n"
            "Detection reads the *flashed firmware*, not the hardware, so duplicates mean\n"
            "at least one board is running firmware for a system it is not wired for.\n"
            "Pin them explicitly instead, using the chip ids above.\n" + board_map_instructions(boards, board_map)
        )

    for b in boards:
        b["target"] = b["system"]
    check_targets(boards, board_map)
    log("targets from firmware self-report (all distinct)")
    return boards


# Every system the bench exists to cover. A run that quietly tests three of the
# four proves nothing about the fourth while still reporting green, which is
# worse than not running: it is a check that has stopped checking. Overridable
# for a bench that has genuinely lost a board - deliberately, by whoever runs
# it, and visibly in the log.
REQUIRED_TARGETS = plan.REQUIRED_TARGETS


def required_targets():
    raw = os.environ.get("VECTOR_HIL_REQUIRED_TARGETS")
    if raw is None:
        return list(REQUIRED_TARGETS)
    return [target.strip() for target in raw.split(",") if target.strip()]


def selected_targets(cli_targets=None):
    """The targets this run is for, or None for the whole bench."""
    if cli_targets:
        return set(cli_targets)
    planned = plan.load_plan()
    return set(planned["targets"]) if planned else None


def check_bench_complete(boards, only=None):
    """Which boards are not on the bench, reported where it shows.

    Every required system has to be there, and where the board map lists
    several boards for one system, all of them.

    Returns what is missing rather than raising: the boards that *are*
    here still have checks worth running, and a run is expensive. The caller
    keeps the result and fails the run at the end - green on three boards out
    of four is the outcome this exists to prevent.
    """
    wanted = [target for target in required_targets() if only is None or target in only]
    if not wanted:
        log("no required targets for this run - running whatever is attached")
        return []
    present = {b.get("target") for b in boards}
    chips = {b.get("chip_id") for b in boards}
    board_map = parse_board_map(os.environ.get("VECTOR_HIL_BOARD_MAP"))
    missing = [target for target in wanted if target not in present]
    for target in wanted:
        mapped = [chip for chip in board_map if board_map[chip] == target]
        if target in present and len(mapped) > 1:
            missing += [f"{target} ({chip})" for chip in mapped if chip not in chips]
    if not missing:
        log("bench is complete: " + ", ".join(wanted))
        return []

    have = ", ".join(f"{b['target']} ({b['port']})" for b in boards) or "nothing"
    log(f"::error::the bench is missing {', '.join(missing)} - only {have} answered")
    summary_once(
        "### Incomplete bench",
        [
            "",
            "### Incomplete bench",
            "",
            f"Missing: **{', '.join(missing)}**. Attached: {have}.",
            "",
            "A run proves nothing about a system that is not on the bench, so this fails the run rather",
            "than reporting green on the boards that happen to be attached. Those are still checked.",
            "",
            "Either put the missing board back (`dev/hil/recover.py`, and check it is in",
            "`VECTOR_HIL_BOARD_MAP`), take it out of that map if it is gone for good, or set `VECTOR_HIL_REQUIRED_TARGETS` on the runner to the systems",
            "the bench really has.",
            "",
            # Which of those it is turns on one question the log could not answer:
            # is the board on the bus at all? A board that is enumerated but silent
            # is a job for the recovery ladder; a board that is simply gone needs
            # someone to replug it, and no amount of draining or resetting will
            # help. The bus listing already exists for an empty bench - an
            # incomplete one deserves it just as much.
            *usb_bus_report(),
        ],
    )
    return missing


# --------------------------------------------------------------------------
# 3. build
# --------------------------------------------------------------------------


# The repo's own list of what it builds. Read rather than restated,
# because a hardcoded copy is a list that goes stale silently.
TARGETS_JSON = REPO_ROOT / "dev" / "ci" / "targets.json"


def buildable_targets():
    """Every distinct hardware target this checkout can build."""
    try:
        entries = json.loads(TARGETS_JSON.read_text())
        targets = {entry.get("hardware_id") or entry["id"] for entry in entries}
    except (OSError, ValueError, KeyError):
        # src/common is shared code, not a system.
        targets = {path.parent.name for path in (REPO_ROOT / "src").glob("*/systemConfig.py")} - {"common"}
    return sorted(targets)


def bench_targets():
    """Targets the bench can actually flash and health-check.

    A system needs a generic game config to boot its board against. One that
    has none yet can be built but not driven, and a board map entry naming it
    is refused with that reason instead of a KeyError three stages later.
    """
    ready = []
    for target in buildable_targets():
        config = DEFAULT_GAMENAME.get(target)
        if config and (REPO_ROOT / "src" / target / "config" / f"{config}.json").exists():
            ready.append(target)
    return ready


def target_labels():
    """{target id: human label} from the repo's target list, for suggestions."""
    labels = {}
    try:
        for entry in json.loads(TARGETS_JSON.read_text()):
            labels.setdefault(entry.get("hardware_id") or entry["id"], entry.get("label", ""))
    except (OSError, ValueError, KeyError):
        pass
    return labels


def suggest_target(name):
    """The target somebody probably meant when they wrote `name`."""
    wanted = (name or "").strip().lower().replace("-", "_").replace(" ", "")
    if not wanted:
        return None
    candidates = {}
    for target, label in target_labels().items():
        candidates[target.lower()] = target
        candidates[target.lower().replace("_", "")] = target
        if label:
            candidates[label.lower()] = target
            candidates["".join(c for c in label if c.isupper()).lower()] = target
    return candidates.get(wanted)


def describe_bad_target(target):
    """Why this target cannot be used, in one sentence plus the way out."""
    if target not in buildable_targets():
        suggestion = suggest_target(target)
        did_you_mean = f" - did you mean {suggestion}?" if suggestion else ""
        return f"{target!r} is not a target in this checkout{did_you_mean} The bench can drive " + ", ".join(bench_targets()) + "."
    return (
        f"{target!r} is a real build target but the bench cannot drive it: src/{target}/config holds no "
        f"generic game config to flash and boot against, so there is nothing to boot the board against. "
        f"The bench can drive " + ", ".join(bench_targets()) + "."
    )


def check_targets(boards, board_map=None):
    """Refuse targets the bench cannot drive, while they are still configuration."""
    bad = sorted({b["target"] for b in boards if b.get("target") not in bench_targets()}, key=str)
    if not bad:
        return

    described = [describe_bad_target(target) for target in bad]
    summary_once(
        "### Board map names a target the bench cannot use",
        [
            "",
            "### Board map names a target the bench cannot use",
            "",
            *[f"- {line}" for line in described],
            *as_block(board_map_instructions(boards, board_map or {})),
        ],
    )
    raise CheckFailure(" ".join(described))


def source_version(target):
    config = REPO_ROOT / "src" / target / "systemConfig.py"
    match = re.search(r'SystemVersion\s*=\s*"([^"]+)"', config.read_text())
    if not match:
        raise CheckFailure(f"could not read SystemVersion from {config}")
    return match.group(1)


# What the firmware names itself to the router (backend.dhcp_hostname): WP-
# and the config's GameInfo.Abbrev, or WP- and the last 3 MAC bytes in hex
# when the config has none. Anything else, the MicroPython default "Pico2W"
# above all, means the name was never set before the board asked for a lease.
HOSTNAME_FALLBACK = re.compile(r"^WP-[0-9A-F]{6}$")


def expected_hostname(abbrev):
    """The DHCP host name a board running a config with this Abbrev must use, or None for the MAC fallback."""
    cleaned = "".join(c for c in str(abbrev or "").upper() if "A" <= c <= "Z" or "0" <= c <= "9" or c == "-").strip("-")
    return ("WP-" + cleaned)[:32] if cleaned else None


def check_hostname(wifi, abbrev):
    """Assert the board's /api/wifi/status reports the host name its config calls for. Returns it."""
    hostname = wifi.get("hostname") if isinstance(wifi, dict) else None
    if not hostname:
        raise CheckFailure(f"/api/wifi/status has no hostname: {wifi!r}")
    expected = expected_hostname(abbrev)
    if expected is None:
        if not HOSTNAME_FALLBACK.match(hostname):
            raise CheckFailure(f"DHCP hostname is {hostname!r}, expected WP-<last 3 MAC bytes> for a config with no Abbrev")
    elif hostname != expected:
        raise CheckFailure(f"DHCP hostname is {hostname!r}, expected {expected!r} from GameInfo.Abbrev")
    return hostname


def config_abbrev(target, config):
    """GameInfo.Abbrev of src/<target>/config/<config>.json, following LinkTo the way the firmware does."""
    config_dir = REPO_ROOT / "src" / target / "config"
    seen = set()
    while config not in seen:
        seen.add(config)
        try:
            info = json.loads((config_dir / f"{config}.json").read_text()).get("GameInfo", {})
        except (OSError, json.JSONDecodeError):
            return None
        if "LinkTo" not in info:
            return info.get("Abbrev")
        config = info["LinkTo"]
    return None


def build(target):
    build_dir = REPO_ROOT / "build" / target
    result = subprocess.run(
        [VENV_PYTHON, "dev/build.py", "--target_hardware", target, "--build-dir", str(build_dir)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.returncode != 0:
        log(result.stdout[-3000:])
        log(result.stderr[-3000:])
        raise CheckFailure(f"build failed for {target}")
    return build_dir


# --------------------------------------------------------------------------
# 4. flash
# --------------------------------------------------------------------------


def write_bench_config(board, workdir):
    ssid = os.environ.get("VECTOR_HIL_WIFI_SSID", "")
    password = os.environ.get("VECTOR_HIL_WIFI_PASSWORD", "")
    game_password = os.environ.get("VECTOR_HIL_GAME_PASSWORD", "hiltest")

    if not ssid or not password:
        raise CheckFailure("VECTOR_HIL_WIFI_SSID / VECTOR_HIL_WIFI_PASSWORD are not set")

    # dev/flash.py builds a MicroPython snippet with single-quoted values, so a
    # single quote anywhere here would produce a syntax error on the board
    # rather than an obvious failure here.
    for name, value in (("ssid", ssid), ("password", password), ("game password", game_password)):
        if "'" in value or "\\" in value:
            raise CheckFailure(f"bench {name} contains a quote or backslash, which dev/flash.py cannot write")

    config = {
        "ssid": ssid,
        "password": password,
        "gamename": DEFAULT_GAMENAME[board["target"]],
        "Gpassword": game_password,
    }
    # One file per board: two boards can share a target and are flashed at once.
    path = workdir / f"hil-config-{board['target']}-{board['chip_id']}.json"
    path.write_text(json.dumps(config))
    return path


def flash(target, port, build_dir, config_path):
    result = subprocess.run(
        # --incremental: checksum every file, copy only what differs, verify.
        # The matrix stage flashes a board the health check flashed minutes
        # earlier, and that second flash is now a check rather than a copy.
        [VENV_PYTHON, "dev/flash.py", str(build_dir), "--port", port, "--incremental", "--write-config", str(config_path)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.returncode != 0:
        # The output travels with the failure rather than being logged here:
        # boards are flashed concurrently, and a line printed from a worker
        # thread lands next to another board's output with nothing to say
        # which board it came from.
        tail = (result.stdout[-2000:] + result.stderr[-2000:]).strip()
        raise CheckFailure(f"flash failed for {target} on {port}:\n      " + "\n      ".join(tail.splitlines()[-20:]))
    # What the checksum flash did: how many files it copied, any it had to
    # copy twice, and that the result was verified. Returned, not printed,
    # for the same reason as above.
    said = [line.strip() for line in result.stdout.splitlines() if "already match" in line or "do not match the build" in line or line.startswith("Verified:") or "Wipe failed" in line]
    return "; ".join(said) or "flashed (no checksum report)"


def flash_boards(boards, workdir):
    """Flash every board at once, and report per board.

    Returns {port: error message}, empty when every board flashed.
    """

    def flash_one(board):
        started = time.monotonic()
        config_path = write_bench_config(board, workdir)
        board["flash_report"] = flash(board["target"], board["port"], REPO_ROOT / "build" / board["target"], config_path)
        # Stamped so a later stage can tell how far into its post-flash boot
        # this board is. dev/flash.py resets at the end, so "flashed" and
        # "busy booting" are the same instant - see wait_out_post_flash_boot.
        board["flashed_at"] = time.monotonic()
        return board["flashed_at"] - started

    errors = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(boards))) as pool:
        futures = {pool.submit(flash_one, board): board for board in boards}
        for future in concurrent.futures.as_completed(futures):
            board = futures[future]
            try:
                elapsed = future.result()
            except CheckFailure as exc:
                errors[board["port"]] = str(exc)
            except Exception as exc:  # noqa: BLE001 - reported per board, never fatal to the others
                errors[board["port"]] = f"{type(exc).__name__}: {exc}"
            else:
                log(f"  ok    {board['port']:16} {board['target']:12} {elapsed:5.1f}s  {board.get('flash_report', '')}")

    for port, error in errors.items():
        log(f"  FAIL  {port}")
        log(f"::error::{error}")
    return errors


# --------------------------------------------------------------------------
# 5. health
# --------------------------------------------------------------------------


# A board is gone from the USB bus for a second or two across a reset, and
# every serial tool answers "no such device" for that whole window.
PORT_RETURN_TIMEOUT = 30

# How long a board needs, after dev/flash.py resets it, before it is safe to
# reset again. Observed post-flash boots run 11-25s; this is the ceiling of
# that plus room to spare, and it is only ever waited out in full for
# whichever board finished flashing last.
POST_FLASH_BOOT_GRACE = 35


def wait_for_port(port, timeout=PORT_RETURN_TIMEOUT):
    """Wait for a port to come back after a reset re-enumerates it."""
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        if os.path.exists(port):
            try:
                open_serial(port).close()
                return
            except Exception as exc:  # noqa: BLE001 - retried until the deadline
                last_error = exc
        time.sleep(0.5)
    detail = f": {last_error}" if last_error else ""
    raise CheckFailure(f"{port} did not come back within {timeout}s{detail}")


def wait_out_post_flash_boot(port, flashed_at, grace=POST_FLASH_BOOT_GRACE):
    """Let a just-flashed board finish the boot dev/flash.py started.

    dev/flash.py ends by resetting the board, so it is already booting by the
    time flash_boards returns - and a second reset landing on top of that
    boot, while the firmware is still reading its freshly written filesystem,
    is what wedges a board. sys11 did exactly that: flashed successfully, then
    refused a reset 90ms later and failed the whole run with no error text to
    explain it. config_matrix.py hit the same wall and answers it by not
    resetting a just-flashed board at all; the health check cannot do that,
    because it checks boards one at a time and would miss the ready marker of
    every board but the first. So it waits the boot out instead.

    Boards are flashed in parallel and checked in sequence, so most have long
    since finished by the time their turn comes and this returns immediately.
    """
    remaining = grace - (time.monotonic() - flashed_at)
    if remaining > 0:
        log(f"    letting the post-flash boot finish before resetting ({remaining:.0f}s)")
        time.sleep(remaining)
    wait_for_port(port)


def _reset(port):
    result = mpremote("connect", port, "exec", "--no-follow", "import machine; machine.reset()", timeout=30)
    if result.returncode != 0:
        # mpremote puts connection errors on stdout, not stderr.
        detail = result.stderr.strip() or result.stdout.strip() or f"mpremote exited {result.returncode} without saying why"
        raise CheckFailure(f"could not reset {port}: {detail}")


def reset_board(port):
    """Reset the board so we own the boot we are about to watch.

    A board that will not take the reset gets the recovery steps (drain, then
    a power cycle of its hub socket) and one more try. Raises CheckFailure
    when it still will not.
    """
    try:
        _reset(port)
        return
    except Exception as exc:  # noqa: BLE001 - a timeout deserves the retry as much as a refusal
        log(f"::warning::{port} did not take a reset ({exc}); running the recovery steps and trying once more")
    method = repair_board(port)
    summary(f"- **{port} stopped answering mid-run** - " + (f"brought back by: {method}" if method else "recovery did not bring it back"))
    if not method:
        raise CheckFailure(f"{port} stopped answering and neither a drain nor a power cycle brought it back")
    try:
        _reset(port)
    except subprocess.TimeoutExpired as exc:
        raise CheckFailure(f"could not reset {port} even after recovery: {exc}")


def wait_for_server(port, timeout=BOOT_TIMEOUT):
    """Watch the boot console until the firmware reports its web server is up.

    Two ways this ends other than success: the board never gets there
    (timeout), or the firmware raises and drops to the REPL (BootCrash). They
    are worth distinguishing - a crash is described by the traceback sitting in
    the console right now, and there is no point waiting out the rest of the
    budget for a marker a dead program will never print.

    Returns the open serial connection so the USB API can reuse it - the
    Pico exposes one CDC endpoint, so a second connection would fight this one.
    """
    started = time.monotonic()
    deadline = started + timeout
    transcript = []
    connection = None
    gone_since = None

    while time.monotonic() < deadline:
        if connection is None:
            try:
                # The port disappears and re-enumerates across the reset, so a
                # failure to open here is expected for the first second or two.
                connection = open_serial(port)
                gone_since = None
            except Exception:
                if os.path.exists(port):
                    gone_since = None
                elif gone_since is None:
                    gone_since = time.monotonic()
                elif time.monotonic() - gone_since > PORT_GONE_SECONDS:
                    raise BoardGone(f"{port} dropped off USB while it was booting and did not come back in {PORT_GONE_SECONDS}s")
                time.sleep(1)
                continue
        try:
            raw = connection.readline()
        except Exception:
            try:
                connection.close()
            except Exception:
                pass
            connection = None
            continue

        if not raw:
            continue
        text = raw.decode(errors="replace").rstrip("\r\n")
        if not text:
            continue
        transcript.append(text)

        if READY_MARKER in text:
            elapsed = time.monotonic() - started
            log(f"    server up after {elapsed:.1f}s ({text.strip()!r})")
            time.sleep(SERVER_SETTLE_SECONDS)
            return connection, transcript

        elapsed = time.monotonic() - started
        if elapsed > CRASH_MARKER_GRACE and any(marker in text for marker in CRASH_MARKERS):
            try:
                connection.close()
            except Exception:
                pass
            raise BootCrash(
                f"{port} dropped to the REPL {elapsed:.1f}s into boot - the firmware raised on the way up:\n      " + _explain_crash(transcript),
                transcript,
            )

    # Before calling it a failure: ask the board directly. The ready marker is
    # printed exactly once, so anything that costs us the moment it goes past -
    # a reset we did not trigger, a board that booted while we were still
    # flashing the next one - looks identical to a board that never came up.
    # A board that answers its API is up, whatever we did or did not see.
    if connection is not None and _server_is_answering(connection):
        log(f"::warning::{port} is answering its API but its ready marker was never seen - " "the marker was probably printed before the console was open")
        return connection, transcript

    if connection is not None:
        try:
            connection.close()
        except Exception:
            pass

    tail = "\n      ".join(transcript[-20:]) or "(nothing on the console)"
    raise CheckFailure(f"{port} never reported its web server within {timeout}s. Last console output:\n      {tail}")


# --------------------------------------------------------------------------
# boot crashes
# --------------------------------------------------------------------------
#
# The Pico 2 W (RP2350) boards have a failure the RP2040 board has never
# shown: a boot dies with "ImportError: no module named X" or "OSError:
# ENOENT" on a file that is on the board. It comes in bursts - the same
# module, two to four boots in a row - and then stops by itself. One retry
# does not cover a burst, and a burst failed runs for PRs that had not
# touched the firmware.
#
# So a crash with that signature is checked against the board itself: it is
# sitting at the REPL with the evidence, and CRASH_PROBE asks it whether the
# files are there. If they are, the crash is the lookup failing rather than
# the build missing a file, and the boot gets more retries than any other
# crash does. A build that really lost a module fails the probe's file list
# and keeps the strict rule. Nothing is hidden either way: every crash is
# counted and reported with what the probe found.

# Boots allowed for a crash that is a lookup failing on a file that exists,
# and for any other crash. Bursts seen so far ran to four boots.
LOOKUP_FLAKE_BOOTS = 6
OTHER_CRASH_BOOTS = 2

# Seconds to leave a board alone before each retry of a lookup flake, by
# attempt. The burst is over within seconds; resetting straight back into it
# is what made four crashes out of one.
LOOKUP_FLAKE_PAUSES = (2, 5, 10, 20, 20)

_LOOKUP_ERRORS = ("ImportError: no module named", "OSError: [Errno 2] ENOENT")

# Runs at the REPL of a board whose application has just exited. Each line it
# prints starts with "P " so it can be picked out of whatever else is on the
# console. It answers, in order:
#   files   - is the filesystem listing intact, and can every file be opened
#   again   - does the import that failed work now, with nothing changed
#   reads   - do repeated stats and reads of the same files agree with each
#             other while the bus capture (PIO) is still running...
#   quiet   - ...and after it is stopped
# The big file read between rounds is there to push the directory blocks out
# of the RP2350's flash cache, so each round reads the flash again.
CRASH_PROBE = """
import os, gc, sys
def _p(*a):
    print('P', *a)
_p('machine', sys.implementation._machine)
_p('mem_free', gc.mem_free(), 'cwd', os.getcwd(), 'path', sys.path)
try:
    _l = sorted(os.listdir())
    _p('files', len(_l), ' '.join(_l))
except Exception as e:
    _l = []
    _p('listdir_error', repr(e))
_p('statvfs', os.statvfs('/'))
_m = %r
if _m:
    try:
        __import__(_m)
        _p('again', 'ok')
    except Exception as e:
        _p('again', repr(e))
"""


def missing_module(text):
    """The module a crash could not import, or None when it names none."""
    match = re.search(r"no module named '([\w.]+)'", text)
    return match.group(1) if match else None


def is_lookup_error(text):
    return any(marker in text for marker in _LOOKUP_ERRORS)


def probe_crashed_board(port, crash_text):
    """Ask a board that crashed at boot what state it is in. Returns the
    probe's lines, or an empty list when the board would not answer."""
    try:
        connection = open_serial(port)
    except Exception as exc:
        log(f"    could not open {port} to examine the crash: {exc}")
        return []
    try:
        output = Repl(connection).enter().exec(CRASH_PROBE % (missing_module(crash_text),), timeout=30)
    except Exception as exc:  # noqa: BLE001 - evidence gathering must never cost the run
        log(f"    could not examine the crash on {port}: {exc}")
        return []
    finally:
        try:
            connection.close()
        except Exception:
            pass
    return [line[2:].strip() for line in output.splitlines() if line.startswith("P ")]


def files_all_present(probe, build_dir):
    """Whether the board's root listing holds every file the build put there."""
    listing = next((line.split()[2:] for line in probe if line.startswith("files ")), None)
    if listing is None:
        return False
    if build_dir is None or not Path(build_dir).is_dir():
        return True
    expected = {entry.name for entry in Path(build_dir).iterdir()}
    return expected <= set(listing)


def boot_and_watch(port, timeout=BOOT_TIMEOUT, build_dir=None, crashes=None):
    """wait_for_server, with the retries a crash at boot has earned.

    The board must already be resetting. Returns (connection, boot log) like
    wait_for_server. Every crash is appended to `crashes` as text, with what
    the board said about itself, whether or not a later boot got past it.
    """
    crashes = crashes if crashes is not None else []
    boots = OTHER_CRASH_BOOTS
    attempt = 0
    revived = False
    while True:
        attempt += 1
        try:
            return wait_for_server(port, timeout=timeout)
        except BoardGone as gone:
            if revived:
                raise
            revived = True
            attempt -= 1
            log(f"::warning::{gone}; running the recovery steps")
            method = repair_board(port)
            summary(f"- **{port} dropped off USB mid-run** - " + (f"brought back by: {method}" if method else "recovery did not bring it back"))
            if not method:
                raise
            reset_board(port)
        except BootCrash as crash:
            text = str(crash)
            probe = []
            flake = False
            if is_lookup_error(text):
                probe = probe_crashed_board(port, text)
                flake = files_all_present(probe, build_dir)
            if flake:
                boots = LOOKUP_FLAKE_BOOTS
            report = text + "".join(f"\n      probe: {line}" for line in probe)
            if flake:
                report += "\n      every file is on the board, so this is the lookup failing, not the build"
            crashes.append(report)
            if attempt >= boots:
                crash.args = (report,)
                raise
            pause = LOOKUP_FLAKE_PAUSES[min(attempt, len(LOOKUP_FLAKE_PAUSES)) - 1] if flake else 0
            log(f"::warning::{port} crashed on boot (boot {attempt} of up to {boots}); retrying{f' in {pause}s' if pause else ''}. {report}")
            time.sleep(pause)
            reset_board(port)


def _server_is_answering(connection):
    """One cheap USB request, to tell 'missed the marker' from 'never booted'."""
    try:
        prime_usb(connection)
        response = UsbApiClient(connection).send_and_receive(route="/api/version", payload=None, timeout=10)
        return response.get("status") == 200
    except Exception:
        return False


def _explain_crash(transcript, lines=14):
    """Pull the traceback out of a boot transcript, for the error message."""
    for index, line in enumerate(transcript):
        if "Traceback (most recent call last)" in line:
            return "\n      ".join(transcript[index : index + lines])
    return "\n      ".join(transcript[-lines:]) or "(nothing on the console)"


def prime_usb(connection):
    """Clear both ends of the serial line before the first API request."""
    try:
        connection.reset_input_buffer()
        connection.reset_output_buffer()
        connection.write(b"\n")
    except Exception as exc:
        log(f"    warning: could not prime the USB link: {exc}")
        return
    # usb_request_handler is scheduled every 1000ms (phew/server.py:342), so
    # give it a turn to consume the flush before the first real request.
    time.sleep(1.5)
    try:
        connection.reset_input_buffer()
    except Exception:
        pass


def get(client, route, expect=200, payload=None):
    response = client.send_and_receive(route=route, payload=payload, timeout=15)
    status = response.get("status")
    if status != expect:
        # The board narrates its own routing failures ("USB REQ: route not
        # found: ..."), but the client discards every line that is not a
        # response. Drain whatever is pending so the reason is visible.
        raise CheckFailure(f"{route} returned {status}, expected {expect}" f"{_drain_serial(client.ser)}")
    return response.get("body")


CONFIGS_LIST_TRIES = 3
CONFIGS_LIST_PAUSE = 3


def configs_list(fetch, where):
    """The board's config list from `fetch()`, asked again when it comes back empty.

    The firmware answers {} when it cannot open its config bundle, and on the
    Pico 2 W boards that open sometimes fails with ENOENT on a file that is
    there - the same lookup failure as the boot crash, caught while running.
    Returns whatever the last try gave; every empty answer is reported.
    """
    configs = None
    for attempt in range(1, CONFIGS_LIST_TRIES + 1):
        configs = fetch()
        if isinstance(configs, dict) and configs:
            return configs
        summary(f"- **{where}: /api/game/configs_list came back empty (try {attempt} of {CONFIGS_LIST_TRIES})** - the board could not read its config bundle")
        log(f"::warning::{where}: /api/game/configs_list came back empty (try {attempt} of {CONFIGS_LIST_TRIES})")
        if attempt < CONFIGS_LIST_TRIES:
            time.sleep(CONFIGS_LIST_PAUSE)
    return configs


def _drain_serial(connection, limit=12):
    """Return any pending board chatter, formatted for an error message."""
    try:
        time.sleep(0.5)
        pending = connection.read(connection.in_waiting or 0)
    except Exception:
        return ""
    if not pending:
        return ""
    lines = [line for line in pending.decode(errors="replace").splitlines() if line.strip()]
    if not lines:
        return ""
    return "\n      board said: " + "\n      board said: ".join(lines[:limit])


# --------------------------------------------------------------------------
# reporting
# --------------------------------------------------------------------------


def _dump_boot_log(board, lines=25):
    """Show what the board actually said. A failed health check is usually
    explained by the boot output, and by this point we already have it."""
    transcript = board.get("boot_log")
    if not transcript:
        return
    log(f"    last {min(lines, len(transcript))} lines of {board['port']} boot console:")
    for line in transcript[-lines:]:
        log(f"      {line}")


# --------------------------------------------------------------------------
# talking to a board that might be wedged
# --------------------------------------------------------------------------
#
# Two traps, both of which cost a bench run before they were understood, and
# both the same shape as the board's own failure: blocking on a buffer that
# nothing is draining.
#
#   * `serial.Serial(timeout=...)` sets the READ timeout only. With no
#     `write_timeout` a write to a board that has stopped reading its OUT
#     endpoint blocks forever - which is exactly the state a wedged board is
#     in, and exactly when the recovery tool needs to write to it.
#   * `flush()` is termios tcdrain. It waits for the kernel's output buffer to
#     reach the device and takes no timeout at all, so it hangs on the same
#     board even when the write did not. We never call it: handing the bytes
#     to the kernel is enough, and every exchange here is synchronised by a
#     read with a deadline rather than by tcdrain.

SERIAL_READ_TIMEOUT = 1
SERIAL_WRITE_TIMEOUT = 5


def open_serial(port, baudrate=115200, read_timeout=SERIAL_READ_TIMEOUT, write_timeout=SERIAL_WRITE_TIMEOUT):
    """Open a board's port with BOTH timeouts set. Always use this."""
    return serial.Serial(port=port, baudrate=baudrate, timeout=read_timeout, write_timeout=write_timeout)


def serial_write(connection, data, what="the board"):
    """Write to a board, refusing to wait forever if it has stopped listening."""
    try:
        connection.write(data)
    except serial.SerialTimeoutException:
        raise CheckFailure(f"timed out writing to {what} after {SERIAL_WRITE_TIMEOUT}s - it has stopped draining its USB endpoint")


class time_limit:
    """Hard ceiling on a block of work, however deep it blocks.

    A backstop rather than a design: every call in here is supposed to be
    bounded, but a board in a bad enough state can block a syscall that no
    library timeout covers, and one board must never be able to hang a bench
    job. SIGALRM interrupts the syscall, so this catches cases the individual
    timeouts miss.
    """

    def __init__(self, seconds, what):
        self.seconds = int(seconds)
        self.what = what

    def _expired(self, _signum, _frame):
        raise CheckFailure(f"{self.what} did not finish within {self.seconds}s and was interrupted")

    def __enter__(self):
        # SIGALRM only reaches the main thread. Off it (the stages that check
        # every board at once) the calls' own timeouts are the only bound.
        self.active = threading.current_thread() is threading.main_thread()
        if self.active:
            self.previous = signal.signal(signal.SIGALRM, self._expired)
            self.started = time.monotonic()
            # A limit set inside another one must hand the outer one back.
            self.outer = signal.alarm(self.seconds)
        return self

    def __exit__(self, *_exc):
        if self.active:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, self.previous)
            if self.outer:
                signal.alarm(max(1, self.outer - int(time.monotonic() - self.started)))
        return False


# --------------------------------------------------------------------------
# raw REPL, over a connection we already hold
# --------------------------------------------------------------------------
#
# Everything below drives the REPL over an open pyserial connection instead of
# shelling out to `mpremote`. That is not a stylistic preference - it is the
# fix for a board that wedged on the bench.
#
# The Pico exposes one CDC endpoint, so using mpremote mid-run means closing
# our connection, letting a second process open the port, and reopening
# afterwards - for every config. On the first such handoff the WPC board
# (MicroPython 1.26.0-preview) stopped responding entirely: silent console, no
# reply to Ctrl-C, for the following 63 attempts. sys11 (1.24.1) survived the
# same treatment 39 times. A running board printing to a CDC endpoint that
# nothing is draining is the difference between them, so the harness now never
# leaves the port unread while the board is running, and never lets a second
# process contend for it. The port is closed only while the board is mid-reset.

CTRL_A = b"\x01"  # enter raw REPL
CTRL_C = b"\x03"  # interrupt whatever is running
CTRL_D = b"\x04"  # execute what was pasted / end-of-output marker

RAW_REPL_BANNER = b"raw REPL; CTRL-B to exit"
REPL_TIMEOUT = 15


class Repl:
    """A raw-REPL session over a connection somebody else owns."""

    def __init__(self, connection):
        self.connection = connection
        self._pending = bytearray()

    def read_until(self, marker, timeout, what):
        """Return everything up to `marker`, keeping what came after it."""
        deadline = time.monotonic() + timeout
        while True:
            index = self._pending.find(marker)
            if index >= 0:
                before = bytes(self._pending[:index])
                del self._pending[: index + len(marker)]
                return before
            if time.monotonic() >= deadline:
                break
            chunk = self.connection.read(self.connection.in_waiting or 1)
            if chunk:
                self._pending.extend(chunk)

        tail = bytes(self._pending[-400:]).decode(errors="replace")
        raise CheckFailure(f"timed out after {timeout}s waiting for {what}. Last output:\n      {tail or '(nothing on the console)'}")

    def enter(self, timeout=REPL_TIMEOUT):
        """Interrupt the running firmware and take the raw REPL.

        Ctrl-C raises KeyboardInterrupt in `main.py`, which ends the
        application and drops to the REPL - the same thing `mpremote` does, and
        the reason this is safe to do to a board we are about to reset anyway.
        """
        self._pending.clear()
        self.connection.reset_input_buffer()
        serial_write(self.connection, CTRL_C + CTRL_C, "the board's REPL")
        time.sleep(0.2)

        serial_write(self.connection, CTRL_A, "the board's REPL")
        self.read_until(RAW_REPL_BANNER, timeout, "the raw REPL prompt")
        self.read_until(b">", timeout, "the raw REPL prompt")
        return self

    def exec(self, code, timeout=REPL_TIMEOUT):
        """Run one snippet and return what it printed."""
        serial_write(self.connection, code.encode() + CTRL_D, "the board's REPL")

        self.read_until(b"OK", timeout, "the board to accept the snippet")
        output = self.read_until(CTRL_D, timeout, "the snippet to finish")
        error = self.read_until(CTRL_D, timeout, "the snippet's exit status")

        if error.strip():
            detail = error.decode(errors="replace").strip().replace("\n", "\n      ")
            raise CheckFailure(f"the board raised an error running the snippet:\n      {detail}")
        return output.decode(errors="replace")

    def reset(self):
        """Reset the board, without waiting for a reply."""
        try:
            serial_write(self.connection, b"import machine; machine.reset()" + CTRL_D, "the board's REPL")
        except Exception as exc:
            raise CheckFailure(f"could not issue a reset over the REPL: {exc}")
        # Let the write reach the board before the port disappears.
        time.sleep(0.5)


def repl_reset(connection):
    """Interrupt whatever the board is doing and reset it, over `connection`."""
    Repl(connection).enter().reset()


DRAIN_SECONDS = 20
DRAIN_QUIET_SECONDS = 2


def read_until_quiet(connection, budget, quiet=DRAIN_QUIET_SECONDS):
    """Read from an open port until it stops producing, or the budget runs out."""
    drained = 0
    deadline = time.monotonic() + budget
    silent_since = time.monotonic()
    while time.monotonic() < deadline:
        chunk = connection.read(connection.in_waiting or 1)
        if chunk:
            drained += len(chunk)
            silent_since = time.monotonic()
        elif time.monotonic() - silent_since >= quiet:
            break
    return drained


def interrupt_board(connection, port, keys=CTRL_C):
    """Send Ctrl-C to a board we have just finished draining.

    Returns whether the board accepted it, which is a diagnosis in its own
    right. Both callers read the console to quiet first, because that is the
    remedy for the common wedge: a firmware blocked writing to stdout is not
    reading stdin either, so the host's OUT endpoint backs up behind it and
    the write times out against the very deadlock it is trying to clear.

    A write that still times out after that is a different animal. It means
    the board is producing output happily and simply never services what we
    send it - and no amount of reading fixes that, because reading is not
    what it is waiting for. /dev/ttyACM0 has been in exactly that state for
    three runs: 85, 95 and 112 bytes read, every single write timed out.
    Retrying the write only spends another five seconds saying so.
    """
    try:
        serial_write(connection, keys, port)
        return True
    except CheckFailure as exc:
        log(f"    {exc}")
        return False


def drain_port(port, seconds=DRAIN_SECONDS):
    """Open a port, read the board's console until it goes quiet, interrupt it.

    Returns (bytes drained, whether the board took the Ctrl-C). A board that
    does not take it is deaf, and only a power cycle helps.
    """
    try:
        connection = open_serial(port)
    except Exception as exc:
        log(f"    could not reopen {port} to unstick it: {exc}")
        return 0, False

    drained = 0
    interrupted = False
    try:
        drained += read_until_quiet(connection, seconds)
        interrupted = interrupt_board(connection, port)
        # Whatever the interrupt shook loose - a KeyboardInterrupt traceback,
        # a REPL banner - is backlog too, and leaving it queued re-wedges the
        # board the moment we close.
        drained += read_until_quiet(connection, DRAIN_QUIET_SECONDS * 2)
    except Exception as exc:
        log(f"    error while draining {port}: {exc}")
    finally:
        try:
            connection.close()
        except Exception:
            pass

    log(f"    drained {drained} byte(s) from {port} and {'sent Ctrl-C' if interrupted else 'could not send Ctrl-C'}")
    return drained, interrupted


# --------------------------------------------------------------------------
# RAM and flash in use
# --------------------------------------------------------------------------

# Run at the REPL of a board whose app has just been stopped: its modules and
# their state are still on the heap, so after a collect this is what the
# firmware holds on to once it is up. mem_info's last line carries the largest
# free run of heap blocks (16 bytes each).
RESOURCE_SNIPPET = """
import gc, os, sys, micropython
gc.collect()
_v = os.statvfs('/')
print('R', 'machine', sys.implementation._machine)
print('R', 'numbers', gc.mem_alloc(), gc.mem_free(), _v[0], _v[2], _v[3])
micropython.mem_info()
"""

PICO_BY_MACHINE = {"Raspberry Pi Pico W with RP2040": "1w", "Raspberry Pi Pico 2 W with RP2350": "2w"}


def parse_resources(output):
    """What RESOURCE_SNIPPET printed, as a dict, or None when it is not all there."""
    machine = re.search(r"^R machine (.+?)\s*$", output, re.M)
    numbers = re.search(r"^R numbers (\d+) (\d+) (\d+) (\d+) (\d+)\s*$", output, re.M)
    largest = re.search(r"max free sz: (\d+)", output)
    if not (machine and numbers and largest):
        return None
    mem_alloc, mem_free, block_size, blocks, free_blocks = (int(n) for n in numbers.groups())
    return {
        "machine": machine.group(1),
        "pico": PICO_BY_MACHINE.get(machine.group(1)),
        "mem_alloc": mem_alloc,
        "mem_free": mem_free,
        "max_free": int(largest.group(1)) * 16,
        "flash_block_size": block_size,
        "flash_blocks": blocks,
        "flash_free_blocks": free_blocks,
    }


def measure_resources(connection):
    """Stop the board's app and read its RAM and flash use off the REPL.

    The app stays stopped: the board is at the REPL afterwards, which is where
    the next stage's inventory puts it anyway. Not reset here, because a
    reset on top of a boot is what wedges a board (wait_out_post_flash_boot).
    """
    output = Repl(connection).enter().exec(RESOURCE_SNIPPET, timeout=30)
    measured = parse_resources(output)
    if measured is None:
        raise CheckFailure(f"the board did not report its RAM and flash use (said {output.strip()[-300:]!r})")
    return measured


# --------------------------------------------------------------------------
# what every stage does before its own work
# --------------------------------------------------------------------------


def prepare_bench(cli_targets=None):
    """The boards this run is for, and the required targets that are missing.

    Returns (boards, missing, board_map). Every board returned answers and has
    its "target" set. A board that does not answer is one board's problem: it
    is reported and left out, and because its target is then absent it shows
    up in `missing`, which the caller turns into a failed run at the end -
    after the boards that do work have been checked.
    """
    ensure_tools_on_path()
    board_map = parse_board_map(os.environ.get("VECTOR_HIL_BOARD_MAP"))

    # A board in BOOTSEL has no serial port, so nothing below can see it. Put
    # firmware back on it first and it joins the run normally. Imported here
    # because trench_coat imports this module.
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import trench_coat

    trench_coat.rescue_bootsel(board_map, REPO_ROOT / "build" / "hil")

    group("Inventory")
    boards = inventory(board_map)
    endgroup()

    for b in boards:
        if not b.get("responsive", True):
            log(f"::error::{b['port']} is not answering and the recovery steps did not bring it back - skipping it")
    boards = [b for b in boards if b.get("responsive", True)]
    if not boards:
        raise CheckFailure("no board on the bench is answering, and recovery did not bring any back.\nRun dev/hil/recover.py by hand to also reflash them over the ROM bootloader.")

    group("Resolve targets")
    boards = resolve_targets(boards, board_map)
    for b in boards:
        log(f"  {b['port']}  ->  {b['target']}")
    only = selected_targets(cli_targets)
    missing = check_bench_complete(boards, only)
    if only is not None:
        # The survey stopped every board's app to ask who it is. The stages
        # reset the boards they test; the rest are started again here.
        for b in boards:
            if b["target"] not in only:
                try:
                    _reset(b["port"])
                except Exception as exc:  # noqa: BLE001 - not this run's board
                    log(f"::warning::{b['port']} ({b['target']}) is not part of this run and could not be restarted: {exc}")
        boards = [b for b in boards if b["target"] in only]
        log(f"this run is for: {', '.join(sorted(only))}")
    endgroup()
    return boards, missing, board_map


# --------------------------------------------------------------------------
# game configuration
# --------------------------------------------------------------------------


def gamename_field_bytes():
    """Width of the `gamename` field in the FRAM `configuration` record."""
    source = (REPO_ROOT / "src" / "common" / "SPI_DataStore.py").read_text()
    match = re.search(r'"<32s32s(\d+)s\d+s"', source)
    if not match:
        raise CheckFailure("could not find the configuration record format in SPI_DataStore.py")
    return int(match.group(1))


SET_CONFIG_SNIPPET = ";".join(
    [
        "import SPI_DataStore as ds",
        "c = ds.read_record('configuration')",
        "c['gamename'] = '{gamename}'",
        "ds.write_record('configuration', c)",
        "print('GAMENAME=' + ds.read_record('configuration')['gamename'])",
    ]
)

# An EM board takes its game name from its own settings record, not from the
# config bundle.
SET_EM_NAME_SNIPPET = ";".join(
    [
        "e = ds.read_record('EMData', 0)",
        "e['gamename'] = '{name}'",
        "ds.write_record('EMData', e, 0)",
    ]
)


def set_game_config(connection, gamename, em_name=None):
    """Point a board at one game config and prove the value survived the write.

    The read-back is the load-bearing part. `gamename` is a fixed-width field
    and struct.pack truncates silently, so a name that is too long is written,
    accepted, and then never matches any config on the next boot. Catching it
    here costs nothing; catching it after the boot costs a boot cycle and
    reports a confusing CONF01.

    `em_name` is the game name to give an EM board, which has no use for
    `gamename`.
    """
    if "'" in gamename or "\\" in gamename:
        raise CheckFailure(f"config name {gamename!r} contains a quote or backslash")

    snippet = SET_CONFIG_SNIPPET.format(gamename=gamename)
    if em_name:
        snippet += ";" + SET_EM_NAME_SNIPPET.format(name=em_name)
    output = Repl(connection).enter().exec(snippet)

    stored = None
    for line in output.splitlines():
        if line.startswith("GAMENAME="):
            stored = line.split("=", 1)[1].strip()
    if stored is None:
        raise CheckFailure(f"board did not read back a gamename after the write (said {output.strip()!r})")

    if stored != gamename:
        limit = gamename_field_bytes()
        detail = ""
        if len(gamename) > limit:
            detail = f" - the FRAM `gamename` field is {limit} bytes and this filename is {len(gamename)}, so no board can ever store it and the config is unreachable in the field"
        raise CheckFailure(f"wrote gamename={gamename!r} but the board stored {stored!r}{detail}")
