#!/usr/bin/env python3
"""Bring a wedged bench board back, without anyone walking over to it.

    cd ~/vector && PATH="$PWD/.venv/bin:$PATH" .venv/bin/python dev/hil/recover.py

A Vector board can deadlock in a way that leaves the USB device enumerated but
the firmware gone: the port is there, `mpremote` opens it, and nothing ever
answers. TrenchCoat names the mechanism in its own source (`src/ray.py`,
`send_command`):

    if nothing ever drains the board's output, the USB CDC buffers fill up,
    MicroPython blocks writing to stdout, and the board deadlocks mid-script

That is what happened to the WPC board on the bench: silent console, no reply
to Ctrl-C, for an hour. `dev/hil/config_matrix.py` no longer creates the
condition, but a board already in it needs getting out, and the bench is
supposed to run unattended.

So this escalates, cheapest first, re-testing after each step:

  1. drain      - read whatever the board has queued and send Ctrl-C. If it is
                  blocked writing to a full CDC buffer, reading is the remedy.
  2. power      - cut and restore power to the board's hub port with uhubctl.
                  The board is USB bus powered (Trench-Coat-Install-Guide.md),
                  so this is a real power cycle, not a signal. Needs a hub that
                  supports per-port power switching.
  3. usb reset  - ask the kernel to re-enumerate the device (USBDEVFS_RESET).
                  Only when the power cycle could not be tried: a reset that
                  landed on an RP2350 board mid boot hung it until somebody
                  pulled the plug, and a power cycle does everything it does.
  4. reflash    - hand the board to TrenchCoat, the team's own tool for
                  recovering a board without the BOOTSEL button. It resets into
                  the ROM bootloader, wipes the whole flash with nuke.uf2, then
                  writes the real firmware. Destructive: the board needs
                  `dev/hil/flash_and_check.py` afterwards to get Vector back.

Only step 4 needs anything from outside the repo: a checkout of
warped-pinball/trench-coat, pinned by commit. dev/hil/trench_coat.py drives
it - the sequence is not reimplemented here.

A board can also hang so hard that it drops off USB altogether, and then it
has no serial port for any of those steps to be aimed at. So every healthy
board's hub socket is written down (HUB_PORTS_FILE) each time this runs, and a
mapped board that is not on USB at all gets its remembered socket power cycled
before anything else.

If all of that fails, the board needs a person: hold BOOTSEL while replugging it.
"""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402
import trench_coat  # noqa: E402
from bench import (  # noqa: E402
    CTRL_C,
    DRAIN_QUIET_SECONDS,
    DRAIN_SECONDS,
    REPO_ROOT,
    CheckFailure,
    endgroup,
    ensure_tools_on_path,
    group,
    interrupt_board,
    list_ports,
    log,
    mpremote,
    open_serial,
    parse_board_map,
    read_until_quiet,
    summary,
    time_limit,
)

# Anything worth saying about a recovery is worth saying in the job summary
# too - see bench.summary for why.
note = summary

# ioctl number for USBDEVFS_RESET, from <linux/usbdevice_fs.h>: _IO('U', 20).
USBDEVFS_RESET = ord("U") << 8 | 20

PROBE_TIMEOUT = 20
SETTLE_SECONDS = 5

# No single step may hang the job. Generous enough for the slowest one - the
# TrenchCoat reflash, which clones, waits for a drive, and writes two UF2s -
# and still short of the workflow's own timeout, so the run always gets to
# print its summary.
STEP_TIMEOUT = 600

USB_RESET_STEP = "reset the USB device"


def responsive(port, timeout=PROBE_TIMEOUT):
    """Can we still get a REPL out of this board?

    Deliberately the cheapest question that distinguishes "wedged" from
    "busy": a board running the Vector application answers this, because
    mpremote interrupts it to do so.
    """
    try:
        result = mpremote("connect", port, "exec", "print('alive')", timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0 and "alive" in result.stdout


def survey(board_map):
    """Report which ports answer, and work out what each dead one should be.

    A wedged board cannot tell us its chip id, so it cannot be looked up in
    VECTOR_HIL_BOARD_MAP directly. What it can be is deduced: ask every board
    that does answer who it is, and whatever targets the map still expects are
    the dead ones. With one board down and the rest alive, that is exact.
    """
    ports = list_ports()
    if not ports:
        raise CheckFailure(bench.no_boards_message())

    alive, dead, claimed = [], [], set()
    note("")
    note("### Boards")
    note("")
    note("```")
    note(f"{'port':16} {'state':14} chip id")
    for port in ports:
        if not responsive(port):
            dead.append(port)
            note(f"{port:16} {'NOT ANSWERING':14} -")
            continue
        alive.append(port)
        try:
            chip = mpremote("connect", port, "exec", "from machine import unique_id;from binascii import hexlify;print(hexlify(unique_id()).decode())", timeout=30)
            chip_id = chip.stdout.strip() if chip.returncode == 0 else None
        except subprocess.TimeoutExpired:
            # Answered once and not the second time. Not our problem to solve
            # here, but it does mean we cannot attribute a target to it.
            chip_id = None
        if chip_id in board_map:
            claimed.add(board_map[chip_id])
            remember_hub_port(chip_id, port)
        note(f"{port:16} {'ok':14} {chip_id or '?'}")

        # Probing a board means interrupting it, which leaves it sitting at a
        # bare REPL with the Vector application stopped. A tool that only meant
        # to look must put it back, or a "nothing to recover" run quietly
        # leaves the whole bench not running its firmware.
        try:
            mpremote("connect", port, "exec", "--no-follow", "import machine; machine.reset()", timeout=30)
        except subprocess.TimeoutExpired:
            log(f"    warning: could not restart {port} after probing it")

    note("```")

    unclaimed = sorted(set(board_map.values()) - claimed)
    targets = {}
    if len(dead) == 1 and len(unclaimed) == 1:
        targets[dead[0]] = unclaimed[0]
        log(f"\n{dead[0]} is the only board not answering and {unclaimed[0]} is the only target unaccounted for, so that is what it is")
    elif dead:
        log(f"\ncannot tell which target {', '.join(dead)} should be ({len(unclaimed)} unaccounted for: {', '.join(unclaimed) or 'none'})")
        log("a reflash needs --target to say which UF2 to use")

    return alive, dead, targets


# --------------------------------------------------------------------------
# 1. drain
# --------------------------------------------------------------------------


def drain(port, seconds=DRAIN_SECONDS):
    """Read whatever is queued until the board goes quiet, then interrupt it.

    This is the only rung of the ladder this runner can always reach - the USB
    reset needs a udev rule and the power cycle needs uhubctl, and neither is
    installed - so it is worth being patient here. A bench run proved the
    point: a board written off after a three-second drain of 63 bytes was read
    with `cat` moments later and turned out to be a healthy, running server
    that had merely blocked on a full output buffer.
    """
    try:
        connection = open_serial(port)
    except Exception as exc:
        log(f"    could not open {port}: {exc}")
        return False

    drained = 0
    interrupted = False
    try:
        drained += read_until_quiet(connection, seconds)
        # Ctrl-C twice: once to break out of a sleep, once for whatever the
        # first one dropped us into.
        interrupted = interrupt_board(connection, port, CTRL_C + CTRL_C)
        drained += read_until_quiet(connection, DRAIN_QUIET_SECONDS * 2)
    except Exception as exc:
        log(f"    error draining {port}: {exc}")
    finally:
        try:
            connection.close()
        except Exception:
            pass

    log(f"    drained {drained} byte(s) and {'sent Ctrl-C' if interrupted else 'could not send Ctrl-C'}")

    # What the two directions did is the diagnosis, and they point at
    # different remedies.
    if drained and not interrupted:
        log("    this board is talking but not listening: it is producing output")
        log("    normally and never servicing what we send it, so no amount of")
        log("    reading will reach it. That is what the USB reset and power")
        log("    cycle rungs are for - see RUNNER_SETUP.md if they are skipped")
        log("    below, because without them there is nothing left to try.")
    elif not drained:
        # A board merely blocked on a full buffer has a backlog to give up the
        # moment somebody reads.
        log("    (nothing queued - so it is not simply blocked on a full output buffer)")

    return True


# --------------------------------------------------------------------------
# 2. usb reset
# --------------------------------------------------------------------------


def usb_device_path(port):
    """Map a board's serial port to its /dev/bus/usb/BBB/DDD node."""
    # realpath: port may be a /dev/serial/by-id link (bench.stable_port).
    name = os.path.basename(os.path.realpath(port))
    link = Path(f"/sys/class/tty/{name}/device")
    try:
        node = link.resolve()
    except OSError as exc:
        log(f"    cannot resolve {link}: {exc}")
        return None

    # The tty hangs off the CDC interface; the device is its parent.
    for candidate in [node] + list(node.parents):
        busnum = candidate / "busnum"
        devnum = candidate / "devnum"
        if busnum.exists() and devnum.exists():
            return Path(f"/dev/bus/usb/{int(busnum.read_text()):03d}/{int(devnum.read_text()):03d}")
    log(f"    could not find the USB device behind {port}")
    return None


def usb_reset(port):
    """Ask the kernel to re-enumerate the device behind `port`."""
    node = usb_device_path(port)
    if node is None:
        return False
    log(f"    resetting {node}")
    try:
        with open(node, "wb") as handle:
            fcntl.ioctl(handle.fileno(), USBDEVFS_RESET, 0)
    except PermissionError:
        log(f"    permission denied on {node} - the runner user needs write access to it (a udev rule, or the plugdev group)")
        return False
    except OSError as exc:
        log(f"    ioctl failed: {exc}")
        return False
    return True


# --------------------------------------------------------------------------
# 3. power cycle
# --------------------------------------------------------------------------


def hub_location(port):
    """Return (hub, port number) for uhubctl, from the device's sysfs path.

    A USB path looks like 1-1.4:1.0 - bus 1, hub at 1-1, port 4. uhubctl wants
    the hub and the port separately.

    Returns None for a device sitting directly on a root hub (1-1:1.0). That is
    not a case worth handling: cutting power there takes down the whole bus and
    every other board on it, which on this bench means killing the two healthy
    boards to recover one. Only a downstream hub port is ours to switch.
    """
    # realpath: port may be a /dev/serial/by-id link (bench.stable_port).
    name = os.path.basename(os.path.realpath(port))
    try:
        node = Path(f"/sys/class/tty/{name}/device").resolve()
    except OSError:
        return None

    for candidate in [node] + list(node.parents):
        if (candidate / "busnum").exists():
            usb_path = candidate.name.split(":")[0]
            if "." in usb_path:
                hub, _, portnum = usb_path.rpartition(".")
                return hub, portnum
            log(f"    {port} is on a root hub ({usb_path}); power cycling it would cut every board on the bus")
            return None
    return None


# Where each board was last seen plugged in, as {chip id: [hub, port number]}.
# Outside the checkout on purpose: actions/checkout cleans the workspace, and
# this has to outlive the run that wrote it.
HUB_PORTS_FILE = Path(os.environ.get("VECTOR_HIL_STATE_DIR") or Path.home() / ".cache" / "vector-hil") / "hub_ports.json"

POWER_OFF_SECONDS = 5
REVIVE_TIMEOUT = 30


def load_hub_ports():
    try:
        return json.loads(HUB_PORTS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def remember_hub_port(chip_id, port):
    """Write down which hub socket a healthy board is in.

    A board that has dropped off USB has no tty to find its socket from, which
    is exactly when the socket is needed. A socket has one board in it, so
    whoever was remembered there before has moved and is forgotten.
    """
    location = hub_location(port)
    if location is None:
        return
    known = load_hub_ports()
    if known.get(chip_id) == list(location):
        return
    known = {chip: where for chip, where in known.items() if where != list(location)}
    known[chip_id] = list(location)
    try:
        HUB_PORTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        HUB_PORTS_FILE.write_text(json.dumps(known, indent=2, sort_keys=True) + "\n")
    except OSError as exc:
        log(f"    could not save {HUB_PORTS_FILE}: {exc}")


def switchable_hubs():
    """(hub locations uhubctl can switch per port, what it said when there are none)."""
    if not shutil.which("uhubctl"):
        return [], "uhubctl is not installed - `sudo apt install uhubctl`"
    try:
        result = subprocess.run(["uhubctl"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"uhubctl did not run: {exc}"
    hubs = re.findall(r"hub (\S+) \[[^\]]*\bppps\b[^\]]*\]", result.stdout)
    detail = (result.stderr or result.stdout).strip().splitlines()
    return hubs, detail[0] if detail else "uhubctl listed no hubs"


def power_cycle_socket(hub, portnum, off_seconds=POWER_OFF_SECONDS):
    """Cut and restore power to one hub socket. True when both halves ran."""
    if not shutil.which("uhubctl"):
        log("    uhubctl is not installed - skipping the power cycle (sudo apt install uhubctl)")
        return False

    def switch(action):
        try:
            result = subprocess.run(["uhubctl", "--location", hub, "--ports", portnum, "--action", action], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log(f"    uhubctl {action} did not run: {exc}")
            return False
        if result.returncode == 0:
            return True
        detail = (result.stderr or result.stdout).strip()
        log(f"    uhubctl {action} failed: {detail}")
        if "No compatible" in detail or "not support" in detail:
            log("    this hub cannot switch port power - a smart hub is the only way to make this step work")
        if "permission" in detail.lower():
            log("    the runner user may not switch hub ports - see the udev rule in RUNNER_SETUP.md")
        return False

    log(f"    power cycling hub {hub} port {portnum}")
    if not switch("off"):
        return False
    time.sleep(off_seconds)
    # A socket left off is a board nobody can reach, so "on" gets a second go.
    return switch("on") or switch("on")


def power_cycle(port):
    """Cut and restore power to the board's hub port.

    The board is powered off the USB cable, so this is the real thing - a cold
    boot, with no dependence on the firmware being alive to cooperate. Needs a
    hub with per-port power switching; plenty do not have it, which is why this
    reports rather than fails.
    """
    location = hub_location(port)
    if location is None:
        log(f"    could not work out which hub port {port} is on")
        return False
    if not power_cycle_socket(*location):
        return False
    try:
        bench.wait_for_port(port)
    except CheckFailure as exc:
        log(f"    {exc}")
    return True


def revive_missing(board_map):
    """Power cycle the socket of every mapped board that is not on USB at all.

    Returns ([targets brought back], [targets still missing]). A socket that
    has something in it is never switched: the board it was remembered for is
    missing, so whatever is there now is a different one.
    """
    present = {serial.lower() for _, serial in bench.list_port_serials()}
    present |= {(b["chip_id"] or "").lower() for b in bench.bootsel_boards()}
    missing = {chip: target for chip, target in board_map.items() if chip.lower() not in present}
    if not missing:
        return [], []

    known = load_hub_ports()
    back, gone = [], []
    for chip, target in sorted(missing.items(), key=lambda item: item[1]):
        if chip not in known:
            # Log only: a map entry for a board that was never on this bench
            # would otherwise put this in every stage's summary.
            log(f"{target} ({chip}) is not on USB and no socket is remembered for it, so there is nothing to power cycle")
            gone.append(target)
            continue
        note("")
        note(f"### {target} ({chip}) is not on USB")
        note("")
        hub, portnum = known[chip]
        if (bench.USB_DEVICES / f"{hub}.{portnum}").exists():
            note(f"- its last socket, hub {hub} port {portnum}, has another device in it now - left alone")
            gone.append(target)
            continue
        if not power_cycle_socket(hub, portnum):
            note(f"- could not power cycle hub {hub} port {portnum}")
            gone.append(target)
            continue
        deadline = time.monotonic() + REVIVE_TIMEOUT
        while time.monotonic() < deadline and chip.lower() not in {serial.lower() for _, serial in bench.list_port_serials()}:
            time.sleep(1)
        if chip.lower() in {serial.lower() for _, serial in bench.list_port_serials()}:
            note(f"- **{target}: back on USB after power cycling hub {hub} port {portnum}**")
            back.append(target)
        else:
            note(f"- power cycled hub {hub} port {portnum} - still not on USB")
            gone.append(target)
    return back, gone


# --------------------------------------------------------------------------
# 4. reflash, using TrenchCoat
# --------------------------------------------------------------------------


def can_complete_a_reflash():
    """Is there any way this runner could write a UF2 once the board is in BOOTSEL?

    Asked *before* anything touches the board into its bootloader, because that
    is a one-way door: it takes a board that is at least enumerated as a serial
    device and turns it into a mass-storage device that only a UF2 (or a
    replug) gets it out of. Doing that with no way to finish the job makes the
    board harder to recover, not easier.
    """
    # picotool first: it is the only route that does not depend on the board
    # presenting a usable drive, which is exactly the case that stranded a
    # bench board here (enumerated, in BOOTSEL, no mountable filesystem).
    if trench_coat.picotool_available():
        return True, "picotool can write over the bootrom, with or without a drive"
    if trench_coat.find_bootloader_drives():
        return True, "a bootloader drive is already mounted"
    if shutil.which("udisksctl"):
        return True, "udisksctl is available to mount the drive"
    if any(Path(root).is_dir() and os.access(root, os.W_OK) for root in trench_coat.MOUNT_ROOTS):
        return True, "an automount directory is writable"
    return False, "nothing here can flash a board in BOOTSEL (no picotool, no udisksctl, no writable automount directory)"


def reflash(port, target, cache_dir, force=False):
    """Hand the board to TrenchCoat, which is the tool for exactly this job.

    Not reimplemented here on purpose. TrenchCoat is what the team uses to
    recover a board without the BOOTSEL button, and its sequence includes the
    step a naive UF2 copy misses: a nuke.uf2 wipe of the whole flash before the
    real firmware, so nothing from the old filesystem survives. See
    dev/hil/trench_coat.py for how it is pointed at one board instead of all of
    them.
    """
    possible, why = can_complete_a_reflash()
    log(f"    {'can' if possible else 'cannot'} finish a reflash here: {why}")
    if not possible and not force:
        log("    not touching the board into BOOTSEL, because that would leave it as a mass-storage")
        log("    device with no way to flash it - strictly worse than how it is now. Install udisksctl")
        log("    on the runner (or pass --force-bootsel) to make this step usable.")
        return False

    return trench_coat.flash(port, target, cache_dir / "trench-coat")


# --------------------------------------------------------------------------


def port_holders(port):
    """Other processes that have `port` open, as "pid command" strings.

    A board that does not answer because something else is talking to it is
    busy, not wedged, and the rungs past a drain are not safe on it: a USB
    reset landing on an RP2350 board in the middle of a boot it was sent by
    another program hung it so completely that only pulling the plug brought
    it back. Only processes this user can see into are found, which on the
    bench is everything that uses the boards.
    """
    device = os.path.realpath(port)
    holders = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if any(os.path.realpath(fd) == device for fd in (entry / "fd").iterdir()):
                command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
                holders.append(f"{entry.name} {command[:120]}")
        except OSError:
            continue
    return holders


def recover(port, target, args):
    """Escalate until the board answers, or until we run out of ideas."""
    holders = port_holders(port)
    if holders:
        note("")
        note(f"### {port} is in use by another program" + (f" ({target})" if target else ""))
        note("")
        for holder in holders:
            note(f"- held open by process {holder}")
        note("- left alone: resetting or power cycling a board that something else is driving can hang it")
        log(f"::error::{port} is not answering because another program has it open ({'; '.join(holders)}). Nothing was reset. Stop that program and run again.")
        return None

    # Power before the USB reset, and the reset only when power could not be
    # tried: see the module docstring for what the reset did to a busy board.
    steps = [("drain the console", lambda: drain(port))]
    if not args.no_power_cycle:
        steps.append(("power cycle the hub port", lambda: power_cycle(port)))
    steps.append((USB_RESET_STEP, lambda: usb_reset(port)))
    if args.reflash:
        if target:
            steps.append(("reflash MicroPython over the ROM bootloader", lambda: reflash(port, target, args.cache_dir, args.force_bootsel)))
        else:
            log(f"::warning::{port}: skipping the reflash step - no target known for this board, pass --target")

    note("")
    note(f"### Recovering {port}" + (f" ({target})" if target else ""))
    note("")

    power_cycled = False
    for name, step in steps:
        if name == USB_RESET_STEP and power_cycled:
            continue
        group(f"{port}: {name}")
        try:
            with time_limit(args.step_timeout, name):
                attempted = step()
        except CheckFailure as exc:
            log(f"::error::{exc}")
            attempted = False
        except Exception as exc:  # noqa: BLE001 - a failed recovery step is not a crash
            log(f"::error::unexpected error: {exc}")
            attempted = False

        if attempted:
            power_cycled = power_cycled or name == "power cycle the hub port"
            time.sleep(SETTLE_SECONDS)
            if responsive(port):
                note(f"- **{port}: recovered by {name}**")
                endgroup()
                return name
            note(f"- {port}: tried {name} - still not answering")
        else:
            note(f"- {port}: could not attempt {name}")
        endgroup()

    return None


def preflight():
    """Report which recovery steps are actually available here.

    Logged only, not put in the job summary: it is the same on every run
    regardless of outcome, so it is noise on a healthy bench and clutter on a
    failing one - what a failure needs is why *that* board did not come back,
    which the per-board recovery notes below already say. Anyone chasing a
    "recovery step not available" hint reads this from the raw log instead.
    """
    ports = []
    try:
        ports = list_ports()
    except CheckFailure:
        pass

    log(f"  serial      ok        {len(ports)} port(s) visible")

    stranded = bench.bootsel_boards()
    if stranded:
        log(f"  bootsel     found     {len(stranded)} board(s) in the ROM bootloader: " + ", ".join(b["chip_id"] or "?" for b in stranded))

    node = usb_device_path(ports[0]) if ports else None
    if node is None:
        log("  usb reset   unknown   no device to check")
    elif os.access(node, os.W_OK):
        log(f"  usb reset   ok        {node} is writable (used only when power cannot be switched)")
    else:
        log(f"  usb reset   no        {node} is not writable - needs a udev rule granting the runner user write access")

    hubs, why_not = switchable_hubs()
    if not hubs:
        log(f"  power       no        {why_not}")
    else:
        log(f"  power       ok        uhubctl can switch ports on hub(s) {', '.join(hubs)}")
        for port in ports:
            location = hub_location(port)
            if location is None or location[0] not in hubs:
                log(f"  {'':11} {'no      '}  {port} is not on one of them, so it cannot be power cycled")
    log(f"  {'':11} {'':9} {len(load_hub_ports())} board socket(s) remembered so far in {HUB_PORTS_FILE} (the survey below adds the rest)")

    possible, why = can_complete_a_reflash()
    log(f"  reflash     {'ok      ' if possible else 'no      '}  {why}")
    log(f"  {'':11} {'':9} TrenchCoat pinned at {trench_coat.TRENCH_COAT_COMMIT[:8]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", action="append", help="recover only this port (repeatable); default is every board that is not answering")
    parser.add_argument("--target", help="target for the dead board, e.g. wpc - only needed when it cannot be deduced")
    parser.add_argument("--no-reflash", dest="reflash", action="store_false", help="stop before replacing the firmware; the board is left as found if the cheaper steps fail")
    parser.add_argument("--no-power-cycle", action="store_true", help="skip the uhubctl step")
    parser.add_argument("--force-bootsel", action="store_true", help="touch the board into BOOTSEL even when nothing here can mount the drive to flash it")
    parser.add_argument("--step-timeout", type=int, default=STEP_TIMEOUT, help=f"hard ceiling on any one recovery step, in seconds (default {STEP_TIMEOUT})")
    parser.add_argument("--cache-dir", type=Path, default=REPO_ROOT / "build" / "hil", help="where to keep the trench-coat checkout")
    args = parser.parse_args()

    ensure_tools_on_path()

    group("What this runner can do")
    preflight()
    endgroup()

    board_map = parse_board_map(os.environ.get("VECTOR_HIL_BOARD_MAP"))

    # Rung 0, before the ladder proper. A board in BOOTSEL has no serial port,
    # so none of the four steps below can even be attempted on it - and it is
    # the one state that is always repairable, because the bootloader is
    # sitting there waiting for a UF2.
    trench_coat.rescue_bootsel(board_map, args.cache_dir)

    if board_map and not args.no_power_cycle and not args.port:
        group("Boards that are not on USB")
        back, gone = revive_missing(board_map)
        if back:
            # A cold boot needs a moment before the survey interrupts it.
            time.sleep(SETTLE_SECONDS)
        if not back and not gone:
            log("every mapped board is on USB")
        for target in gone:
            log(f"::warning::{target} is not on USB and could not be brought back by a power cycle")
        endgroup()

    group("Survey")
    alive, dead, targets = survey(board_map)
    endgroup()

    if args.port:
        dead = [port for port in args.port]
        log(f"recovering {', '.join(dead)} because --port says so")
    if not dead:
        log(f"\nall {len(alive)} board(s) are answering - nothing to recover")
        return 0

    recovered, lost = [], []
    for port in dead:
        target = args.target or targets.get(port)
        log("")
        log(f"recovering {port}" + (f" (expected to be {target})" if target else " (target unknown)"))
        method = recover(port, target, args)
        if method:
            recovered.append((port, method))
        else:
            lost.append(port)

    log("")
    log("=" * 60)
    for port, method in recovered:
        log(f"  recovered  {port:16} by: {method}")
    for port in lost:
        log(f"  NOT ANSWERING {port}")
    log("=" * 60)

    if lost:
        log("")
        log(f"{len(lost)} board(s) need a person at the bench:")
        log("  hold the BOOTSEL button while replugging the USB cable, then run")
        log("  dev/hil/flash_and_check.py to put Vector back on it.")
        # A board that would not answer is not necessarily a board that is
        # gone, and saying so matters: "still dead" sent a maintainer looking
        # for a bricked Pico when the board in question was running the
        # application and printing to its console the whole time, and only
        # ever refused input.
        log("")
        log("  (a board here has failed every rung this runner can reach, which is not")
        log("  the same as being bricked - check the drain output above for what it was")
        log("  doing, and RUNNER_SETUP.md for the rungs that were skipped)")
        return 1

    log("")
    log("Every board answers again. A board recovered by the reflash step is running")
    log("bare MicroPython, so run dev/hil/flash_and_check.py before trusting the bench.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CheckFailure as exc:
        log(f"::error::{exc}")
        sys.exit(1)
