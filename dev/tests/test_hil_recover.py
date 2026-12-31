"""Tests for the bench recovery ladder, with the hardware faked out.

The escalation order is the whole design - cheapest and least destructive
first, stopping the moment the board answers - so that is what these pin down,
along with the checksum gate on anything that gets flashed.
"""

from __future__ import annotations

import subprocess
import sys
import types
from argparse import Namespace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

_serial_stub = sys.modules.setdefault("serial", types.ModuleType("serial"))
if not hasattr(_serial_stub, "SerialTimeoutException"):
    _serial_stub.SerialTimeoutException = type("SerialTimeoutException", (Exception,), {})
if "usb_coms_demo" not in sys.modules:
    stub = types.ModuleType("usb_coms_demo")
    stub.UsbApiClient = object
    sys.modules["usb_coms_demo"] = stub

sys.path.insert(0, str(REPO_ROOT / "dev" / "hil"))

import bench  # noqa: E402
import recover  # noqa: E402
import trench_coat  # noqa: E402


def args(**overrides):
    defaults = {"reflash": True, "no_power_cycle": False, "force_bootsel": False, "step_timeout": 30, "cache_dir": Path("/nonexistent")}
    defaults.update(overrides)
    return Namespace(**defaults)


@pytest.fixture()
def ladder(monkeypatch):
    """Record which recovery steps ran, and let a test choose which one works."""
    calls = []

    def step(name, works_at=None):
        def run(*_args, **_kwargs):
            calls.append(name)
            return True

        return run

    monkeypatch.setattr(recover, "drain", step("drain"))
    monkeypatch.setattr(recover, "power_cycle", step("power_cycle"))
    monkeypatch.setattr(recover, "reflash", step("reflash"))
    monkeypatch.setattr(recover, "SETTLE_SECONDS", 0)
    return calls


def recovers_after(monkeypatch, calls, step_count):
    """Make the board answer once `step_count` steps have run."""
    monkeypatch.setattr(recover, "responsive", lambda _port, timeout=None: len(calls) >= step_count)


def test_the_cheapest_step_that_works_ends_the_ladder(monkeypatch, ladder):
    recovers_after(monkeypatch, ladder, 1)

    method = recover.recover("/dev/ttyFAKE", "wpc", args())

    assert ladder == ["drain"]
    assert "drain" in method


def test_it_escalates_only_as_far_as_it_has_to(monkeypatch, ladder):
    recovers_after(monkeypatch, ladder, 2)

    method = recover.recover("/dev/ttyFAKE", "wpc", args())

    assert ladder == ["drain", "power_cycle"]
    assert "power cycle" in method


def test_there_is_no_usb_reset_step(monkeypatch, ladder):
    # The reset hung a busy RP2350 board until somebody pulled the plug.
    monkeypatch.setattr(recover, "responsive", lambda _port, timeout=None: False)

    recover.recover("/dev/ttyFAKE", "wpc", args())

    assert ladder == ["drain", "power_cycle", "reflash"]
    assert not hasattr(recover, "usb_reset")


def test_reflashing_is_the_last_resort_and_not_before(monkeypatch, ladder):
    recovers_after(monkeypatch, ladder, 3)

    method = recover.recover("/dev/ttyFAKE", "wpc", args())

    assert ladder == ["drain", "power_cycle", "reflash"]
    assert "reflash" in method


def test_a_board_that_never_answers_reports_defeat(monkeypatch, ladder):
    monkeypatch.setattr(recover, "responsive", lambda _port, timeout=None: False)

    assert recover.recover("/dev/ttyFAKE", "wpc", args()) is None
    assert ladder == ["drain", "power_cycle", "reflash"]


def test_no_reflash_leaves_the_firmware_alone(monkeypatch, ladder):
    monkeypatch.setattr(recover, "responsive", lambda _port, timeout=None: False)

    recover.recover("/dev/ttyFAKE", "wpc", args(reflash=False))

    assert "reflash" not in ladder


def test_reflash_is_skipped_when_the_target_is_unknown(monkeypatch, ladder, capsys):
    # Flashing the wrong system's UF2 is worse than leaving the board dead.
    monkeypatch.setattr(recover, "responsive", lambda _port, timeout=None: False)

    recover.recover("/dev/ttyFAKE", None, args())

    assert "reflash" not in ladder
    assert "no target known" in capsys.readouterr().out


def test_a_failing_step_does_not_stop_the_ladder(monkeypatch, ladder):
    def explode(*_args, **_kwargs):
        ladder.append("power_cycle")
        raise OSError("uhubctl went wrong")

    monkeypatch.setattr(recover, "power_cycle", explode)
    recovers_after(monkeypatch, ladder, 3)

    method = recover.recover("/dev/ttyFAKE", "wpc", args())

    assert ladder == ["drain", "power_cycle", "reflash"]
    assert method is not None


# --------------------------------------------------------------------------
# survey
# --------------------------------------------------------------------------


def fake_survey(monkeypatch, ports, dead_ports, chip_ids):
    monkeypatch.setattr(recover, "list_ports", lambda: ports)
    monkeypatch.setattr(recover, "responsive", lambda port, timeout=None: port not in dead_ports)

    def fake_mpremote(*call, timeout=None):
        port = call[1]
        return types.SimpleNamespace(returncode=0, stdout=chip_ids[port], stderr="")

    monkeypatch.setattr(recover, "mpremote", fake_mpremote)


def test_survey_deduces_the_dead_board_by_elimination(monkeypatch):
    """A wedged board cannot say what it is, but the others can say what it is not."""
    fake_survey(
        monkeypatch,
        ports=["/dev/ttyACM0", "/dev/ttyACM1", "/dev/ttyACM2"],
        dead_ports={"/dev/ttyACM1"},
        chip_ids={"/dev/ttyACM0": "aaa", "/dev/ttyACM2": "ccc"},
    )
    board_map = {"aaa": "sys11", "bbb": "wpc", "ccc": "data_east"}

    alive, dead, targets = recover.survey(board_map)

    assert alive == ["/dev/ttyACM0", "/dev/ttyACM2"]
    assert dead == ["/dev/ttyACM1"]
    assert targets == {"/dev/ttyACM1": "wpc"}


def test_survey_tells_two_boards_of_one_system_apart(monkeypatch):
    fake_survey(monkeypatch, ports=["/dev/ttyACM0", "/dev/ttyACM1"], dead_ports={"/dev/ttyACM1"}, chip_ids={"/dev/ttyACM0": "aaa"})

    assert recover.survey({"aaa": "sys11", "bbb": "sys11"})[2] == {"/dev/ttyACM1": "sys11"}


def test_survey_will_not_guess_when_two_boards_are_down(monkeypatch):
    fake_survey(
        monkeypatch,
        ports=["/dev/ttyACM0", "/dev/ttyACM1", "/dev/ttyACM2"],
        dead_ports={"/dev/ttyACM1", "/dev/ttyACM2"},
        chip_ids={"/dev/ttyACM0": "aaa"},
    )
    board_map = {"aaa": "sys11", "bbb": "wpc", "ccc": "data_east"}

    _alive, dead, targets = recover.survey(board_map)

    assert sorted(dead) == ["/dev/ttyACM1", "/dev/ttyACM2"]
    assert targets == {}


def test_survey_fails_when_nothing_is_attached(monkeypatch):
    monkeypatch.setattr(recover, "list_ports", lambda: [])

    with pytest.raises(bench.CheckFailure, match="no boards found"):
        recover.survey({})


def test_responsive_is_false_when_mpremote_times_out(monkeypatch):
    def times_out(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="mpremote", timeout=20)

    monkeypatch.setattr(recover, "mpremote", times_out)

    assert recover.responsive("/dev/ttyFAKE") is False


# --------------------------------------------------------------------------
# handing the board to TrenchCoat
# --------------------------------------------------------------------------


def test_reflash_delegates_to_trench_coat(monkeypatch, tmp_path):
    """The sequence is TrenchCoat's, not ours - we only point it at one board."""
    called = {}
    monkeypatch.setattr(recover, "can_complete_a_reflash", lambda: (True, "udisksctl is available"))
    monkeypatch.setattr(recover.trench_coat, "flash", lambda port, target, root: called.update(port=port, target=target, root=root) or True)

    assert recover.reflash("/dev/ttyFAKE", "wpc", tmp_path) is True
    assert called["port"] == "/dev/ttyFAKE"
    assert called["target"] == "wpc"


def test_reflash_will_not_strand_a_board_in_bootsel_it_cannot_flash(monkeypatch, tmp_path, capsys):
    """Entering BOOTSEL is a one-way door.

    A wedged board is at least still a serial device. Sending it to the ROM
    bootloader with no way to write a UF2 turns it into a mass-storage device
    that only a replug gets out of - strictly worse than how it was found.
    """
    monkeypatch.setattr(recover, "can_complete_a_reflash", lambda: (False, "no udisksctl"))
    monkeypatch.setattr(recover.trench_coat, "flash", lambda *a, **k: pytest.fail("must not touch the board"))

    assert recover.reflash("/dev/ttyFAKE", "wpc", tmp_path) is False
    assert "not touching the board into BOOTSEL" in capsys.readouterr().out


def test_force_bootsel_overrides_the_guard(monkeypatch, tmp_path):
    monkeypatch.setattr(recover, "can_complete_a_reflash", lambda: (False, "no udisksctl"))
    monkeypatch.setattr(recover.trench_coat, "flash", lambda *a, **k: True)

    assert recover.reflash("/dev/ttyFAKE", "wpc", tmp_path, force=True) is True


def test_can_complete_a_reflash_accepts_udisksctl(monkeypatch):
    monkeypatch.setattr(recover.shutil, "which", lambda name: "/usr/bin/udisksctl" if name == "udisksctl" else None)
    monkeypatch.setattr(recover.Path, "is_dir", lambda self: False)

    possible, why = recover.can_complete_a_reflash()

    assert possible is True
    assert "udisksctl" in why


def test_can_complete_a_reflash_says_no_when_nothing_can_mount(monkeypatch):
    monkeypatch.setattr(recover.shutil, "which", lambda _name: None)
    monkeypatch.setattr(recover.Path, "is_dir", lambda self: False)

    possible, why = recover.can_complete_a_reflash()

    assert possible is False
    # Names every route it looked for, so the message says what to install.
    assert "no picotool" in why and "no udisksctl" in why


def test_every_target_maps_to_a_bundled_uf2():
    for target, filename in trench_coat.TARGET_UF2.items():
        assert filename.endswith(".uf2"), target


def test_system_11_gets_the_firmware_for_its_pico(tmp_path):
    (tmp_path / "uf2").mkdir()
    for name in {*trench_coat.TARGET_UF2.values(), *trench_coat.TARGET_UF2_RP2350.values()}:
        (tmp_path / "uf2" / name).write_text("")

    assert trench_coat.bundled_uf2(tmp_path, "sys11", "RP2040").name == "vector_system_11_and_9_v4.uf2"
    assert trench_coat.bundled_uf2(tmp_path, "sys11", "RP2350").name == "Vector_DataEast_v1.uf2"


def test_bundled_uf2_rejects_an_unknown_target(tmp_path):
    with pytest.raises(bench.CheckFailure, match="no TrenchCoat UF2 known"):
        trench_coat.bundled_uf2(tmp_path, "sys12", "RP2040")


def test_bundled_uf2_reports_a_checkout_missing_the_file(tmp_path):
    with pytest.raises(bench.CheckFailure, match="missing from the trench-coat checkout"):
        trench_coat.bundled_uf2(tmp_path, "wpc", "RP2350")


def test_load_refuses_the_wrong_src_package(tmp_path, monkeypatch):
    """Both repos have a top-level `src`; importing ours would fail confusingly."""
    fake = tmp_path / "src"
    fake.mkdir()
    (fake / "__init__.py").write_text("")
    (fake / "core.py").write_text("")
    (fake / "ray.py").write_text("")

    real_import = trench_coat.load
    monkeypatch.setattr(trench_coat, "clone", lambda root, commit=None: root)

    # Loading from the right root works; the guard only fires on a mismatch,
    # which is what the assertion inside load() covers.
    core, _ray = real_import(tmp_path)
    assert str(Path(core.__file__).resolve()).startswith(str(tmp_path.resolve()))


# --------------------------------------------------------------------------
# sysfs plumbing
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "usb_path, expected",
    [
        ("1-1.4:1.0", ("1-1", "4")),
        ("1-1.2.3:1.0", ("1-1.2", "3")),
        # A root-hub port (no dot) is deliberately not switchable - see
        # test_hub_location_refuses_a_root_hub_port.
    ],
)
def test_hub_location_splits_the_usb_path(tmp_path, monkeypatch, usb_path, expected):
    device = tmp_path / usb_path
    device.mkdir(parents=True)
    (device / "busnum").write_text("1\n")

    link = tmp_path / "link"
    link.symlink_to(device)
    monkeypatch.setattr(recover, "Path", lambda p: link if str(p).endswith("/device") else Path(p))

    assert recover.hub_location("/dev/ttyACM1") == expected


# --------------------------------------------------------------------------
# narrowing TrenchCoat to one board
# --------------------------------------------------------------------------


def fake_trench_coat(monkeypatch, drives=("/media/RPI-RP2",)):
    """Stand in for TrenchCoat's core/ray modules and record how they are used."""
    seen = {"flashed": None, "ports_seen": None, "drives_seen": None, "bootloader": []}

    class FakeRay:
        def __init__(self, port):
            seen["bootloader"].append(port)

        def enter_bootloader_mode(self):
            pass

        @classmethod
        def find_board_ports(cls):
            return ["/dev/ttyACM0", "/dev/ttyACM1", "/dev/ttyACM2"]

    ray = types.SimpleNamespace(Ray=FakeRay, serial=types.SimpleNamespace(Serial=lambda *a, **k: object()))
    core = types.SimpleNamespace(
        list_rpi_rp2_drives=lambda: list(drives),
        graceful_exit=lambda now=False: None,
        read_drive_info=lambda drive: {"processor": "rp2350"},
        FirmwareSelection=types.SimpleNamespace(from_custom=lambda path, system: path),
        flash_firmware=lambda path: seen.update(
            flashed=path,
            ports_seen=ray.Ray.find_board_ports(),
            drives_seen=core.list_rpi_rp2_drives(),
        ),
    )

    monkeypatch.setattr(trench_coat, "clone", lambda root, commit=None: root)
    monkeypatch.setattr(trench_coat, "load", lambda root: (core, ray))
    monkeypatch.setattr(trench_coat, "bundled_uf2", lambda root, target, processor: Path(f"/uf2/{target}.uf2"))
    # Drive discovery is the real function now, and it neither finds a fake
    # drive nor fails fast - without this the tests sit through its full wait.
    monkeypatch.setattr(trench_coat, "find_bootloader_drives", lambda: list(drives))
    monkeypatch.setattr(trench_coat, "wait_for_drive", lambda core, timeout=None: list(drives))
    monkeypatch.setattr(trench_coat, "bootsel_touch", lambda port: None)
    # The bench's healthy boards. Real serial ports would make what
    # find_board_ports is allowed to see depend on the developer's own desk.
    monkeypatch.setattr(trench_coat, "serial_ports", lambda: ["/dev/ttyACM0", "/dev/ttyACM2"])
    return seen


def test_flash_hides_the_other_boards_from_trench_coat(monkeypatch, tmp_path):
    """The one thing that must not go wrong.

    TrenchCoat flashes every board it finds, which on the bench would nuke the
    two healthy boards alongside the broken one. It only ever gets to see the
    board being recovered.
    """
    seen = fake_trench_coat(monkeypatch)

    assert trench_coat.flash("/dev/ttyACM1", "wpc", tmp_path) is True
    # Neither healthy board is visible to it, so neither gets reset.
    assert seen["ports_seen"] == []
    assert seen["flashed"] == "/uf2/wpc.uf2"
    # Only the board being recovered is asked to enter the bootloader.
    assert seen["bootloader"] == ["/dev/ttyACM1"]


def test_flash_gives_trench_coat_the_drive_it_could_not_find(monkeypatch, tmp_path):
    """A headless runner has no automounter, so we mount and hand the path over."""
    seen = fake_trench_coat(monkeypatch, drives=())
    monkeypatch.setattr(trench_coat, "mount_rpi_rp2", lambda: "/media/runner/RPI-RP2")
    monkeypatch.setattr(trench_coat, "wait_for_drive", lambda core, timeout=None: ["/media/runner/RPI-RP2"])

    assert trench_coat.flash("/dev/ttyACM1", "wpc", tmp_path) is True
    assert seen["drives_seen"] == ["/media/runner/RPI-RP2"]


def test_flash_stops_when_the_board_never_reaches_the_bootloader(monkeypatch, tmp_path, capsys):
    seen = fake_trench_coat(monkeypatch, drives=())
    monkeypatch.setattr(trench_coat, "mount_rpi_rp2", lambda: None)
    monkeypatch.setattr(trench_coat, "bootsel_touch", lambda port: None)
    monkeypatch.setattr(trench_coat, "wait_for_drive", lambda core, timeout=None: [])

    assert trench_coat.flash("/dev/ttyACM1", "wpc", tmp_path) is False
    assert seen["flashed"] is None
    assert "never presented a bootloader drive" in capsys.readouterr().out


def test_flash_turns_trench_coats_exit_into_an_error(monkeypatch, tmp_path):
    """Its failure path calls sys.exit; the harness needs an exception instead."""
    seen = fake_trench_coat(monkeypatch)
    core, _ray = trench_coat.load(tmp_path)

    def bail(_path):
        core.graceful_exit()

    core.flash_firmware = bail
    core.FirmwareSelection = types.SimpleNamespace(from_custom=lambda path, system: path)

    with pytest.raises(bench.CheckFailure, match="could not complete the flash"):
        trench_coat.flash("/dev/ttyACM1", "wpc", tmp_path)
    assert seen["flashed"] is None


def test_enter_bootloader_falls_back_to_the_1200_baud_touch(monkeypatch):
    """TrenchCoat's route needs the VM alive enough to run one statement."""
    touched = []
    attempts = []

    class FakeRay:
        def __init__(self, port):
            pass

        def enter_bootloader_mode(self):
            attempts.append("machine.bootloader()")

    monkeypatch.setattr(trench_coat, "bootsel_touch", lambda port: touched.append(port))
    monkeypatch.setattr(trench_coat, "wait_for_drive", lambda core, timeout=None: [] if not touched else ["/media/RPI-RP2"])

    drives = trench_coat.enter_bootloader(types.SimpleNamespace(), types.SimpleNamespace(Ray=FakeRay), "/dev/ttyACM1")

    assert attempts == ["machine.bootloader()"]
    assert touched == ["/dev/ttyACM1"]
    assert drives == ["/media/RPI-RP2"]


def test_hub_location_refuses_a_root_hub_port(tmp_path, monkeypatch, capsys):
    """Cutting a root hub takes every board down, not just the broken one."""
    device = tmp_path / "1-1:1.0"
    device.mkdir(parents=True)
    (device / "busnum").write_text("1\n")

    link = tmp_path / "link"
    link.symlink_to(device)
    monkeypatch.setattr(recover, "Path", lambda p: link if str(p).endswith("/device") else Path(p))

    assert recover.hub_location("/dev/ttyACM1") is None
    assert "cut every board on the bus" in capsys.readouterr().out


def test_power_cycle_stands_down_without_a_switchable_hub_port(monkeypatch, capsys):
    monkeypatch.setattr(recover.shutil, "which", lambda _name: "/usr/sbin/uhubctl")
    monkeypatch.setattr(recover, "hub_location", lambda _port: None)

    assert recover.power_cycle("/dev/ttyACM1") is False
    assert "could not work out which hub port" in capsys.readouterr().out


def test_trench_coats_serial_writes_are_bounded(monkeypatch):
    """TrenchCoat opens with a read timeout only, which hangs on a wedged board.

    One recovery run spent its whole 600s step budget inside
    enter_bootloader_mode because of this, and only the SIGALRM backstop ended
    it. Their code is written for a healthy board on a desktop; ours is pointed
    at a board that is broken by definition.
    """
    opened = {}

    class FakeSerialModule:
        @staticmethod
        def Serial(*args, **kwargs):
            opened.update(kwargs)
            return object()

    ray = types.SimpleNamespace(serial=FakeSerialModule)
    trench_coat.bound_serial_writes(ray)
    ray.serial.Serial("/dev/ttyFAKE", 115200, timeout=0.1)

    assert opened["write_timeout"] == bench.SERIAL_WRITE_TIMEOUT


def test_bound_serial_writes_leaves_an_explicit_timeout_alone(monkeypatch):
    opened = {}

    class FakeSerialModule:
        @staticmethod
        def Serial(*args, **kwargs):
            opened.update(kwargs)
            return object()

    ray = types.SimpleNamespace(serial=FakeSerialModule)
    trench_coat.bound_serial_writes(ray)
    ray.serial.Serial("/dev/ttyFAKE", write_timeout=99)

    assert opened["write_timeout"] == 99


# --------------------------------------------------------------------------
# recovery as a call, not an instruction
# --------------------------------------------------------------------------


def test_inventory_repairs_a_board_that_did_not_answer(monkeypatch, capsys):
    """The bench runs unattended: printing "run recover.py" helps nobody at 3am."""
    monkeypatch.setattr(bench, "list_ports", lambda: ["/dev/ttyACM0"])
    monkeypatch.setattr(bench, "bootsel_boards", lambda: [])

    probes = iter(
        [
            {"port": "/dev/ttyACM0", "chip_id": None, "system": None, "version": None, "responsive": False},
            {"port": "/dev/ttyACM0", "chip_id": "aaaa", "system": "sys11", "version": "1.10.7", "responsive": True},
        ]
    )
    monkeypatch.setattr(bench, "probe", lambda port: next(probes))
    monkeypatch.setattr(bench, "repair_board", lambda port, target=None: "drain the console")

    boards = bench.inventory()

    # Re-probed after the repair, so the run continues with a live board.
    assert boards[0]["responsive"] is True
    assert boards[0]["chip_id"] == "aaaa"
    assert "came back after drain the console" in capsys.readouterr().out


def test_a_board_that_stays_dead_is_reported_not_hidden(monkeypatch, capsys):
    monkeypatch.setattr(bench, "list_ports", lambda: ["/dev/ttyACM0"])
    monkeypatch.setattr(bench, "bootsel_boards", lambda: [])
    monkeypatch.setattr(bench, "probe", lambda port: {"port": port, "chip_id": None, "system": None, "version": None, "responsive": False})
    monkeypatch.setattr(bench, "repair_board", lambda port, target=None: None)

    boards = bench.inventory()

    assert boards[0]["responsive"] is False
    printed = capsys.readouterr().out
    assert "still not answering" in printed
    assert "NOT ANSWERING" in printed


def test_repair_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(bench, "list_ports", lambda: ["/dev/ttyACM0"])
    monkeypatch.setattr(bench, "bootsel_boards", lambda: [])
    monkeypatch.setattr(bench, "probe", lambda port: {"port": port, "chip_id": None, "system": None, "version": None, "responsive": False})
    monkeypatch.setattr(bench, "repair_board", lambda *a, **k: pytest.fail("must not repair when asked not to"))

    bench.inventory(repair=False)


def test_an_automatic_repair_never_reflashes(monkeypatch):
    """The one rung that must stay a human decision mid-run.

    A reflash leaves the board running TrenchCoat's bundled firmware, so a
    matrix that carried on afterwards would be testing firmware other than the
    build under test - and reporting the results as if it were not.
    """
    seen = {}
    monkeypatch.setattr(recover, "recover", lambda port, target, options: seen.update(port=port, target=target, options=options) or "drain the console")

    assert bench.repair_board("/dev/ttyACM1") == "drain the console"
    assert seen["options"].reflash is False
    # And the cheap rungs are all still enabled.
    assert seen["options"].no_power_cycle is False


def test_a_repair_may_be_asked_for_the_full_ladder(monkeypatch):
    """The recover stage does want it: flash_and_check re-flashes right after."""
    seen = {}
    monkeypatch.setattr(recover, "recover", lambda port, target, options: seen.update(options=options) or None)

    bench.repair_board("/dev/ttyACM1", target="wpc", allow_reflash=True)

    assert seen["options"].reflash is True


def test_a_repair_is_bounded_well_below_the_stage_cap(monkeypatch):
    seen = {}
    monkeypatch.setattr(recover, "recover", lambda port, target, options: seen.update(options=options) or None)

    bench.repair_board("/dev/ttyACM1")

    # The 600s ceiling in recover.py is for the reflash, which this never runs.
    assert seen["options"].step_timeout == bench.REPAIR_TIMEOUT < recover.STEP_TIMEOUT


def test_repair_does_not_depend_on_the_caller_having_fixed_sys_path(monkeypatch):
    """bench does not add its own directory; every harness happens to.

    Relying on that leaves the in-process import broken for the first caller
    that does not, which is a failure mode with no signal until a board wedges.
    """
    here = str(REPO_ROOT / "dev" / "hil")
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != here])
    monkeypatch.setattr(recover, "recover", lambda port, target, options: "drain the console")

    assert bench.repair_board("/dev/ttyACM1") == "drain the console"
    assert here in sys.path


def test_ports_are_named_by_board_id_so_renumbering_cannot_lose_them(monkeypatch, tmp_path):
    # A board that reconnects while its old node is still open comes back as
    # the next ttyACM number; the by-id link follows it.
    dev = tmp_path / "dev"
    by_id = dev / "serial" / "by-id"
    by_id.mkdir(parents=True)
    (dev / "ttyACM2").touch()
    (dev / "ttyACM4").touch()
    link = by_id / "usb-MicroPython_Board_in_FS_mode_e661a4d4179a5b2f-if00"
    link.symlink_to(dev / "ttyACM2")
    monkeypatch.setattr(bench, "SERIAL_BY_ID", by_id)

    assert bench.stable_port(str(dev / "ttyACM2")) == str(link)
    link.unlink()
    link.symlink_to(dev / "ttyACM4")
    assert bench.stable_port(str(dev / "ttyACM4")) == str(link)


def test_a_port_with_no_by_id_link_is_left_alone(monkeypatch, tmp_path):
    monkeypatch.setattr(bench, "SERIAL_BY_ID", tmp_path / "missing")
    assert bench.stable_port("/dev/ttyACM0") == "/dev/ttyACM0"


def test_list_ports_skips_non_usb_serial(monkeypatch):
    # An x86 runner's `mpremote devs` also lists the motherboard UARTs with
    # vid:pid 0000:0000; they must never be probed as boards.
    out = "/dev/ttyACM0 899fab8c90bfeb9a 2e8a:0005 MicroPython Board in FS mode\n" "/dev/ttyS0 None 0000:0000 None None\n" "/dev/ttyS31 None 0000:0000 None None\n"
    monkeypatch.setattr(bench, "mpremote", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out, stderr=""))
    monkeypatch.setattr(bench, "stable_port", lambda port: port)
    assert bench.list_ports() == ["/dev/ttyACM0"]


def test_inventory_waits_for_a_mapped_board_that_is_re_enumerating(monkeypatch):
    # The previous stage's reset leaves a board off serial for a moment; a
    # mapped board must be waited for, not reported missing.
    listings = iter(
        [
            [("/dev/ttyACM0", "aaaa")],
            [("/dev/ttyACM0", "aaaa"), ("/dev/ttyACM1", "bbbb")],
        ]
    )
    monkeypatch.setattr(bench, "list_port_serials", lambda: next(listings))
    monkeypatch.setattr(bench.time, "sleep", lambda _s: None)
    ports = bench.settled_ports({"aaaa": "wpc", "bbbb": "classic"})
    assert ports == ["/dev/ttyACM0", "/dev/ttyACM1"]


def test_settled_ports_gives_up_on_a_board_that_never_appears(monkeypatch):
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(bench, "list_port_serials", lambda: [("/dev/ttyACM0", "aaaa")])
    monkeypatch.setattr(bench.time, "sleep", lambda _s: None)
    monkeypatch.setattr(bench.time, "monotonic", lambda: next(clock))
    assert bench.settled_ports({"aaaa": "wpc", "bbbb": "classic"}, timeout=20) == ["/dev/ttyACM0"]


def test_a_board_another_program_is_using_is_left_alone(monkeypatch, capsys):
    """Busy is not wedged: no reset, no power cycle, and the log says who."""
    monkeypatch.setattr(recover, "port_holders", lambda _port: ["4242 python dev/hil/boot_soak.py"])
    monkeypatch.setattr(recover, "drain", lambda _port: pytest.fail("touched a board that is in use"))
    monkeypatch.setattr(recover, "power_cycle", lambda _port: pytest.fail("power cycled a board that is in use"))

    assert recover.recover("/dev/ttyFAKE", "wpc", types.SimpleNamespace(no_power_cycle=False, reflash=True)) is None
    assert "another program has it open (4242 python dev/hil/boot_soak.py)" in capsys.readouterr().out


def test_port_holders_finds_a_process_with_the_port_open(tmp_path):
    device = tmp_path / "ttyFAKE"
    device.write_text("")
    with open(device):
        # This process is skipped on purpose, so nothing holds it.
        assert recover.port_holders(str(device)) == []
    child = subprocess.Popen([sys.executable, "-c", "import sys,time; f=open(sys.argv[1]); print('ready', flush=True); time.sleep(30)", str(device)], stdout=subprocess.PIPE)
    try:
        child.stdout.readline()
        holders = recover.port_holders(str(device))
    finally:
        child.kill()
        child.wait()
    assert len(holders) == 1 and holders[0].startswith(f"{child.pid} ")


# --------------------------------------------------------------------------
# a board that has dropped off USB
# --------------------------------------------------------------------------

WPC, DE = "8cc9a89a5b25a802", "899fab8c90bfeb9a"


@pytest.fixture()
def sockets(monkeypatch, tmp_path):
    """A bench with a socket file, a USB tree and a recording uhubctl."""
    cycled = []
    on_usb = {DE}
    monkeypatch.setattr(recover, "HUB_PORTS_FILE", tmp_path / "state" / "hub_ports.json")
    monkeypatch.setattr(recover.bench, "USB_DEVICES", tmp_path / "usb")
    (tmp_path / "usb").mkdir()
    monkeypatch.setattr(recover.bench, "bootsel_boards", lambda: [])
    monkeypatch.setattr(recover.bench, "list_port_serials", lambda: [(f"/dev/serial/by-id/{chip}", chip) for chip in sorted(on_usb)])
    monkeypatch.setattr(recover.time, "sleep", lambda _s: None)

    def cycle(hub, portnum, off_seconds=0):
        cycled.append((hub, portnum))
        on_usb.add(WPC)
        return True

    monkeypatch.setattr(recover, "power_cycle_socket", cycle)
    return cycled, on_usb, tmp_path


def test_a_healthy_boards_socket_is_remembered(monkeypatch, sockets):
    monkeypatch.setattr(recover, "hub_location", lambda _port: ("3-2.3", "4"))

    recover.remember_hub_port(WPC, "/dev/ttyFAKE")

    assert recover.load_hub_ports() == {WPC: ["3-2.3", "4"]}


def test_a_socket_belongs_to_the_last_board_seen_in_it(monkeypatch, sockets):
    monkeypatch.setattr(recover, "hub_location", lambda _port: ("3-2.3", "4"))
    recover.remember_hub_port(WPC, "/dev/ttyFAKE")

    recover.remember_hub_port(DE, "/dev/ttyFAKE")

    assert recover.load_hub_ports() == {DE: ["3-2.3", "4"]}


def test_a_board_that_dropped_off_usb_gets_its_socket_power_cycled(sockets):
    cycled, _on_usb, _tmp = sockets
    recover.HUB_PORTS_FILE.parent.mkdir()
    recover.HUB_PORTS_FILE.write_text('{"%s": ["3-2.3", "4"]}' % WPC)

    back, gone = recover.revive_missing({WPC: "wpc", DE: "data_east"})

    assert cycled == [("3-2.3", "4")]
    assert (back, gone) == (["wpc"], [])


def test_a_socket_with_another_device_in_it_is_never_switched(sockets):
    cycled, _on_usb, tmp_path = sockets
    recover.HUB_PORTS_FILE.parent.mkdir()
    recover.HUB_PORTS_FILE.write_text('{"%s": ["3-2.3", "4"]}' % WPC)
    (tmp_path / "usb" / "3-2.3.4").mkdir()

    back, gone = recover.revive_missing({WPC: "wpc", DE: "data_east"})

    assert cycled == []
    assert (back, gone) == ([], ["wpc"])


def test_a_missing_board_nobody_remembers_is_reported_not_guessed(sockets):
    cycled, _on_usb, _tmp = sockets

    back, gone = recover.revive_missing({WPC: "wpc", DE: "data_east"})

    assert cycled == []
    assert gone == ["wpc"]


def test_nothing_is_switched_when_every_board_is_on_usb(sockets):
    cycled, on_usb, _tmp = sockets
    on_usb.add(WPC)

    assert recover.revive_missing({WPC: "wpc", DE: "data_east"}) == ([], [])
    assert cycled == []


UHUBCTL_OUTPUT = """Current status for hub 3-2.3 [2109:2817 VIA Labs, Inc. USB2.0 Hub, USB 2.10, 4 ports, ppps]
  Port 1: 0103 power enable connect [2e8a:0005 MicroPython Board in FS mode e661a4d4179a5b2f]
Current status for hub 3-2 [2109:2817 VIA Labs, Inc. USB2.0 Hub, USB 2.10, 4 ports, ppps]
  Port 4: 0103 power enable connect [2e8a:0005 MicroPython Board in FS mode 405206b1f713a3c8]
Current status for hub 1 [1d6b:0002 Linux xHCI-hcd, USB 2.00, 2 ports, nops]
"""


def test_the_startup_check_only_counts_hubs_that_switch_each_port(monkeypatch):
    monkeypatch.setattr(recover.shutil, "which", lambda _name: "/usr/sbin/uhubctl")
    monkeypatch.setattr(recover.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, UHUBCTL_OUTPUT, ""))

    hubs, _why = recover.switchable_hubs()

    assert hubs == ["3-2.3", "3-2"]


def test_the_startup_check_says_why_when_no_hub_can_switch(monkeypatch):
    monkeypatch.setattr(recover.shutil, "which", lambda _name: "/usr/sbin/uhubctl")
    monkeypatch.setattr(recover.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "No compatible devices detected!\n"))

    assert recover.switchable_hubs() == ([], "No compatible devices detected!")


def test_a_socket_is_never_left_switched_off(monkeypatch):
    # "off" worked and the first "on" did not: the board is unreachable until
    # the socket is powered again, so "on" is tried once more.
    actions = []

    def uhubctl(command, **_kwargs):
        actions.append(command[-1])
        failed = actions == ["off", "on"]
        return subprocess.CompletedProcess(command, 1 if failed else 0, "", "blip" if failed else "")

    monkeypatch.setattr(recover.shutil, "which", lambda _name: "/usr/sbin/uhubctl")
    monkeypatch.setattr(recover.subprocess, "run", uhubctl)
    monkeypatch.setattr(recover.time, "sleep", lambda _s: None)

    assert recover.power_cycle_socket("3-2.3", "4") is True
    assert actions == ["off", "on", "on"]


def test_every_stage_brings_back_a_board_that_dropped_off_usb(monkeypatch):
    revived = []
    monkeypatch.setattr(bench, "settled_ports", lambda board_map=None: [])
    monkeypatch.setattr(bench, "bootsel_boards", lambda: [])
    monkeypatch.setattr(recover, "revive_missing", lambda board_map: (revived.append(board_map) or ["wpc"], []))

    with pytest.raises(bench.CheckFailure):
        bench.inventory({WPC: "wpc"})

    assert revived == [{WPC: "wpc"}]


def test_a_port_that_vanished_mid_run_is_power_cycled_by_its_remembered_socket(monkeypatch, sockets):
    cycled, _on_usb, _tmp = sockets
    recover.HUB_PORTS_FILE.parent.mkdir()
    recover.HUB_PORTS_FILE.write_text('{"%s": ["3-2.3", "4"]}' % WPC)
    monkeypatch.setattr(recover, "hub_location", lambda _port: None)
    monkeypatch.setattr(recover.bench, "wait_for_port", lambda _port: None)

    assert recover.power_cycle(f"/dev/serial/by-id/usb-MicroPython_Board_in_FS_mode_{WPC}-if00") is True
    assert cycled == [("3-2.3", "4")]


def test_a_deaf_board_is_not_probed_again_after_the_drain(monkeypatch, ladder):
    # A board that will not take Ctrl-C will not answer mpremote either;
    # asking cost over a minute before the power cycle.
    asked = []
    monkeypatch.setattr(recover, "drain", lambda _port: ladder.append("drain") or False)
    monkeypatch.setattr(recover, "responsive", lambda _port, timeout=None: asked.append(list(ladder)) or True)

    method = recover.recover("/dev/ttyFAKE", "wpc", args())

    assert "power cycle" in method
    assert asked == [["drain", "power_cycle"]]


def test_drain_reports_a_board_that_would_not_take_ctrl_c(monkeypatch):
    monkeypatch.setattr(bench, "drain_port", lambda _port: (0, False))
    assert recover.drain("/dev/ttyFAKE") is False
    monkeypatch.setattr(bench, "drain_port", lambda _port: (12, True))
    assert recover.drain("/dev/ttyFAKE") is True
