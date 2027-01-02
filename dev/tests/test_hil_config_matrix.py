"""Tests for the parts of the HIL config matrix that do not need a board.

Everything that touches serial, mpremote or a real board is out of reach here;
what is testable is the expectation side - how the harness reads the repo's
config JSON, which configs it decides to run, and in what order - plus the
filename-length rule that decides whether a config can be reached at all.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import types
from argparse import Namespace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# bench.py imports pyserial (which ships with mpremote) and dev/usb_coms_demo.
# Neither is needed for the pure helpers under test and neither is guaranteed to
# be installed wherever these tests run, so stand them in before the import.
_serial_stub = sys.modules.setdefault("serial", types.ModuleType("serial"))
if not hasattr(_serial_stub, "SerialTimeoutException"):
    _serial_stub.SerialTimeoutException = type("SerialTimeoutException", (Exception,), {})
if "usb_coms_demo" not in sys.modules:
    stub = types.ModuleType("usb_coms_demo")
    stub.UsbApiClient = object
    sys.modules["usb_coms_demo"] = stub

sys.path.insert(0, str(REPO_ROOT / "dev" / "hil"))

import bench  # noqa: E402
import config_matrix as cm  # noqa: E402


def write_config(directory: Path, name: str, game_name: str, **sections) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"GameInfo": {"GameName": game_name, "System": "WPC"}}
    payload.update(sections)
    (directory / f"{name}.json").write_text(json.dumps(payload))


@pytest.fixture()
def fake_repo(tmp_path, monkeypatch):
    """A repo-shaped tree with one target and three configs."""
    config_dir = tmp_path / "src" / "wpc" / "config"
    write_config(config_dir, "AttackMars_11", "Attack from Mars", Adjustments={"Type": 0})
    write_config(config_dir, "Generic_WPC", "Generic System WPC", Adjustments={"Type": 0})
    write_config(config_dir, "Taxi_L4", "Taxi")
    monkeypatch.setattr(cm, "REPO_ROOT", tmp_path)
    return tmp_path


def args(**overrides) -> Namespace:
    defaults = {"configs": None, "limit": None}
    defaults.update(overrides)
    return Namespace(**defaults)


def test_source_configs_reads_names_and_adjustments(fake_repo):
    configs = cm.source_configs("wpc")

    assert configs["AttackMars_11"] == {"name": "Attack from Mars", "adjustments": True, "switches": False}
    # Taxi_L4 declares no Adjustments section, which is what decides whether
    # /api/adjustments/status is held to 200 on the bench.
    assert configs["Taxi_L4"] == {"name": "Taxi", "adjustments": False, "switches": False}


def test_source_configs_records_switch_definitions(fake_repo):
    write_config(
        fake_repo / "src" / "wpc" / "config",
        "SwitchGame",
        "Switch Game",
        Switches={"Type": 20, "Names": [["Start button", 50]]},
    )

    assert cm.source_configs("wpc")["SwitchGame"]["switches"] is True


def test_source_configs_does_not_require_diagnostics_for_unsupported_or_undefined_switches(fake_repo):
    write_config(fake_repo / "src" / "wpc" / "config", "NoSwitchSupport", "No Switch Support", Switches={"Type": 0, "Length": 23})
    write_config(fake_repo / "src" / "wpc" / "config", "NoSwitchNames", "No Switch Names", Switches={"Type": 10, "Length": 72})

    configs = cm.source_configs("wpc")

    assert configs["NoSwitchSupport"]["switches"] is False
    assert configs["NoSwitchNames"]["switches"] is False


def test_source_configs_rejects_a_config_with_no_game_name(fake_repo):
    (fake_repo / "src" / "wpc" / "config" / "Broken_L1.json").write_text(json.dumps({"GameInfo": {}}))

    with pytest.raises(bench.CheckFailure, match="GameInfo.GameName"):
        cm.source_configs("wpc")


def test_source_configs_rejects_unparseable_json(fake_repo):
    (fake_repo / "src" / "wpc" / "config" / "Broken_L1.json").write_text("{nope")

    with pytest.raises(bench.CheckFailure, match="not valid JSON"):
        cm.source_configs("wpc")


def test_source_configs_rejects_an_unknown_target(fake_repo):
    with pytest.raises(bench.CheckFailure, match="no config directory"):
        cm.source_configs("nosuchtarget")


def test_select_configs_defaults_to_every_config(fake_repo):
    names, configs = cm.select_configs("wpc", args())

    assert names == sorted(configs) == ["AttackMars_11", "Generic_WPC", "Taxi_L4"]


def test_select_configs_honours_an_explicit_list(fake_repo):
    names, _ = cm.select_configs("wpc", args(configs="Taxi_L4, AttackMars_11"))

    assert names == ["Taxi_L4", "AttackMars_11"]


def test_select_configs_rejects_an_unknown_name(fake_repo):
    with pytest.raises(bench.CheckFailure, match="Nonexistent_L1"):
        cm.select_configs("wpc", args(configs="Nonexistent_L1"))


def test_select_configs_applies_the_limit(fake_repo):
    names, _ = cm.select_configs("wpc", args(limit=2))

    assert names == ["AttackMars_11", "Generic_WPC"]


def test_gamename_field_width_comes_from_the_firmware_source():
    # Not hard-coded in the harness: widening the FRAM field in SPI_DataStore.py
    # must move this number, or the harness would keep enforcing a stale limit.
    assert bench.gamename_field_bytes() == 16


def test_no_config_name_exceeds_the_gamename_field():
    """A config whose filename is longer than the field can never be selected.

    write_record packs `gamename` into a fixed-width field and struct.pack
    truncates silently, so the truncated name matches nothing at boot and the
    board comes up on safe defaults with CONF01 - while the web UI happily
    offers the config. The bench catches this per board; catching it here is
    cheaper and fails an ordinary PR instead of 20 minutes of bench time.

    Two configs did exceed it, which is what the bench found first:
    GilliganIsland_L9 and HarleyDavidson_L3, both 17 characters. They were
    shortened to GilliganIsle_L9 and HarleyDavid_L3 in #380, so the list of
    known offenders this test used to carry is gone and the rule is now
    absolute.
    """
    limit = bench.gamename_field_bytes()
    too_long = sorted(path.stem for path in (REPO_ROOT / "src").glob("*/config/*.json") if len(path.stem.encode()) > limit)

    assert too_long == [], f"config filenames longer than the {limit}-byte FRAM gamename field: {', '.join(too_long)}"


# --------------------------------------------------------------------------
# the assertions themselves, with the board faked out
# --------------------------------------------------------------------------


class FakeClient:
    def __init__(self, *_args):
        pass

    def close(self):
        pass


def responder(responses):
    """A stand-in for bench.get over a fake board."""

    def fake_get(_client, route, expect=200):
        body = responses[route]
        if isinstance(body, Exception):
            raise body
        return body

    return fake_get


def healthy(config="AttackMars_11", name="Attack from Mars", hostname="WP-AFM"):
    return {
        # HDWR02 is expected on a bare bench board with nothing driving the bus.
        "/api/fault": ["HDWR02: No Bus Activity"],
        "/api/game/active_config": {"active_config": config},
        "/api/game/name": name,
        "/api/leaders": [],
        "/api/adjustments/status": {"profiles": [], "adjustments_support": True},
        "/api/diagnostics/switches": [],
        # AttackMars_11.json has Abbrev AFM; a config without one is on the MAC fallback.
        "/api/wifi/status": {"ssid": "bench", "rssi": -50, "connected": True, "hostname": hostname},
    }


def test_check_booted_config_passes_when_the_board_reports_the_configured_game(monkeypatch):
    monkeypatch.setattr(cm, "get", responder(healthy()))

    name = cm.check_booted_config(FakeClient(), "wpc", "AttackMars_11", {"name": "Attack from Mars", "adjustments": True})

    assert name == "Attack from Mars"


def test_check_booted_config_requires_switch_records_when_config_declares_switches(monkeypatch):
    monkeypatch.setattr(cm, "get", responder(healthy(config="Hook_501", name="Hook")))

    with pytest.raises(bench.CheckFailure, match="no switch records"):
        cm.check_booted_config(FakeClient(), "data_east", "Hook_501", {"name": "Hook", "adjustments": True, "switches": True})


def test_check_booted_config_accepts_valid_switch_records_for_configured_switches(monkeypatch):
    responses = healthy(config="StarTrek_201", name="Star Trek", hostname="WP-ST25")
    responses["/api/diagnostics/switches"] = [{"row": 3, "col": 2, "val": 100, "label": "Switch 18"}]
    monkeypatch.setattr(cm, "get", responder(responses))

    assert cm.check_booted_config(FakeClient(), "data_east", "StarTrek_201", {"name": "Star Trek", "adjustments": True, "switches": True}) == "Star Trek"


def test_check_booted_config_catches_a_silent_fallback_to_the_generic_config(monkeypatch):
    """The failure this harness exists for.

    A config that fails to apply raises nothing an outside observer can see:
    GameDefsLoad drops to safe_defaults and the board serves a generic
    definition, healthy in every other respect. Only the game name gives it
    away.
    """
    monkeypatch.setattr(cm, "get", responder(healthy(name="Generic System")))

    with pytest.raises(bench.CheckFailure, match="fell back to a generic definition"):
        cm.check_booted_config(FakeClient(), "wpc", "AttackMars_11", {"name": "Attack from Mars", "adjustments": True})


def test_check_booted_config_catches_a_board_running_a_different_config(monkeypatch):
    monkeypatch.setattr(cm, "get", responder(healthy(config="Taxi_L4")))

    with pytest.raises(bench.CheckFailure, match="active config is 'Taxi_L4'"):
        cm.check_booted_config(FakeClient(), "wpc", "AttackMars_11", {"name": "Attack from Mars", "adjustments": True})


def test_check_booted_config_accepts_the_game_name_as_the_active_config_on_em(monkeypatch):
    # EM answers /api/game/active_config with the game name (backend.py:481).
    monkeypatch.setattr(cm, "get", responder(healthy(config="EM Machine", name="EM Machine", hostname="WP-1A2B3C")))

    name = cm.check_booted_config(FakeClient(), "em", "EM_machine_", {"name": "EM Machine", "adjustments": False})

    assert name == "EM Machine"


def test_check_booted_config_catches_the_firmware_default_hostname(monkeypatch):
    """Pico2W means the name was never set before the board asked for a lease."""
    monkeypatch.setattr(cm, "get", responder(healthy(hostname="Pico2W")))

    with pytest.raises(bench.CheckFailure, match="Pico2W"):
        cm.check_booted_config(FakeClient(), "wpc", "AttackMars_11", {"name": "Attack from Mars", "adjustments": True})


@pytest.mark.parametrize(
    "abbrev, hostname",
    [
        ("TNG", "WP-TNG"),
        ("tng", "WP-TNG"),
        ("G'N'R", "WP-GNR"),
        ("Rocky & B", "WP-ROCKYB"),
        ("-T2-", "WP-T2"),
        ("X" * 40, "WP-" + "X" * 29),
    ],
)
def test_expected_hostname_mirrors_the_firmware(abbrev, hostname):
    assert bench.expected_hostname(abbrev) == hostname


@pytest.mark.parametrize("abbrev", [None, "", "  ", "&!"])
def test_expected_hostname_falls_back_without_a_usable_abbrev(abbrev):
    assert bench.expected_hostname(abbrev) is None


def test_check_hostname_wants_the_abbrev_when_the_config_has_one():
    assert bench.check_hostname({"hostname": "WP-TNG"}, "TNG") == "WP-TNG"
    with pytest.raises(bench.CheckFailure, match="expected 'WP-TNG'"):
        bench.check_hostname({"hostname": "WP-1A2B3C"}, "TNG")


def test_check_hostname_wants_the_mac_fallback_without_one():
    assert bench.check_hostname({"hostname": "WP-1A2B3C"}, None) == "WP-1A2B3C"
    with pytest.raises(bench.CheckFailure, match="MAC"):
        bench.check_hostname({"hostname": "Pico2W"}, None)
    with pytest.raises(bench.CheckFailure, match="no hostname"):
        bench.check_hostname({"ssid": "bench"}, None)


def test_config_abbrev_follows_linkto(tmp_path, monkeypatch):
    config_dir = tmp_path / "src" / "sys11" / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "Big_Guns_LA.json").write_text('{"GameInfo": {"GameName": "Big Guns", "LinkTo": "Big_Guns_L8"}}')
    (config_dir / "Big_Guns_L8.json").write_text('{"GameInfo": {"GameName": "Big Guns", "Abbrev": "BG"}}')
    (config_dir / "Loop_A.json").write_text('{"GameInfo": {"LinkTo": "Loop_B"}}')
    (config_dir / "Loop_B.json").write_text('{"GameInfo": {"LinkTo": "Loop_A"}}')
    monkeypatch.setattr(bench, "REPO_ROOT", tmp_path)

    assert bench.config_abbrev("sys11", "Big_Guns_LA") == "BG"
    assert bench.config_abbrev("sys11", "Loop_A") is None
    assert bench.config_abbrev("sys11", "Missing") is None


@pytest.mark.parametrize(
    "faults, expected",
    [
        (["CONF01: Invalid Configuration"], "safe defaults"),
        (["CONF00: Unknown Configuration Error"], "safe defaults"),
        (["HDWR01: Early Bus Activity"], "safe mode"),
        (["HDWR00: Unknown Hardware Error"], "unexpected fault"),
    ],
)
def test_check_faults_rejects_anything_that_invalidates_the_result(monkeypatch, faults, expected):
    monkeypatch.setattr(cm, "get", responder({"/api/fault": faults}))

    with pytest.raises(bench.CheckFailure, match=expected):
        cm.check_faults(FakeClient(), "AttackMars_11")


def test_check_faults_allows_the_bare_bench_fault(monkeypatch):
    monkeypatch.setattr(cm, "get", responder({"/api/fault": ["HDWR02: No Bus Activity"]}))

    cm.check_faults(FakeClient(), "AttackMars_11")


def test_check_adjustments_fails_when_the_config_declares_the_section(monkeypatch):
    monkeypatch.setattr(cm, "get", responder({"/api/adjustments/status": bench.CheckFailure("returned 500")}))

    with pytest.raises(bench.CheckFailure, match="500"):
        cm.check_adjustments(FakeClient(), "AttackMars_11", declares_adjustments=True)


def test_check_adjustments_only_warns_for_a_config_with_no_adjustments(monkeypatch, capsys):
    # A known firmware gap rather than a config problem - see check_adjustments().
    monkeypatch.setattr(cm, "get", responder({"/api/adjustments/status": bench.CheckFailure("returned 500")}))

    cm.check_adjustments(FakeClient(), "Taxi_L4", declares_adjustments=False)

    assert "::warning::Taxi_L4" in capsys.readouterr().out


def test_check_bundle_reports_a_config_missing_from_the_build(monkeypatch):
    monkeypatch.setattr(cm, "get", responder({"/api/game/configs_list": {"Taxi_L4": {"name": "Taxi"}}}))

    with pytest.raises(bench.CheckFailure, match="AttackMars_11"):
        cm.check_bundle(FakeClient(), "wpc", {"Taxi_L4": {"name": "Taxi"}, "AttackMars_11": {"name": "Attack from Mars"}})


def test_check_bundle_reports_a_game_name_that_drifted_from_the_source(monkeypatch):
    monkeypatch.setattr(cm, "get", responder({"/api/game/configs_list": {"Taxi_L4": {"name": "Taksi"}}}))

    with pytest.raises(bench.CheckFailure, match="bundle says 'Taksi'"):
        cm.check_bundle(FakeClient(), "wpc", {"Taxi_L4": {"name": "Taxi"}})


# --------------------------------------------------------------------------
# the matrix loop, and what it does when a board stops answering
# --------------------------------------------------------------------------


class FakeSession:
    """Stands in for a board. `dies_after` makes it stop answering mid-run."""

    def __init__(self, port, boot_timeout=None, dies_after=None):
        self.port = port
        self.boot_timeout = boot_timeout
        self.dies_after = dies_after
        self.connection = object()
        self.client = FakeClient()
        self.boot_log = []
        self.configs_set = []
        self.boots = 0
        self.starts = 0
        self.start_resets = []
        self.nudges = 0
        self.crashes = []
        self.restored = False

    def start(self, reset=True):
        self.starts += 1
        self.start_resets.append(reset)
        return self.wait_for_boot()

    def wait_for_boot(self):
        self.boots += 1
        if self.dies_after is not None and self.boots > self.dies_after:
            self.client = None
            self.connection = None
            raise bench.CheckFailure(f"{self.port} never reported its web server within 90s")
        self.client = FakeClient()
        self.connection = object()
        return self.client

    def ensure_connected(self):
        if self.connection is None:
            return self.wait_for_boot()
        return self.client

    def set_config(self, gamename, em_name=None):
        if self.client is None:
            raise bench.CheckFailure(f"could not reach the REPL on {self.port}")
        self.configs_set.append(gamename)

    def reboot(self):
        self.connection = None

    def nudge(self):
        self.nudges += 1
        self.close()

    def close(self):
        self.connection = None
        self.client = None


def run_board(monkeypatch, fake_repo, session, check=None, **arg_overrides):
    """Drive run_matrix against a fake board. `check` replaces the assertions."""
    if check is None:

        def check(_client, _target, _config, expected):
            return expected["name"]

    monkeypatch.setattr(cm, "Session", lambda port, boot_timeout=None, build_dir=None: session)
    monkeypatch.setattr(cm, "check_bundle", lambda *a, **k: None)
    monkeypatch.setattr(cm, "check_booted_config", check)
    monkeypatch.setattr(cm, "restore_default", lambda s, _target: setattr(s, "restored", True))

    defaults = {"configs": None, "limit": None, "keep_going": True, "boot_timeout": 90, "config_timeout": 60}
    just_flashed = defaults.pop("just_flashed", False)
    defaults.update(arg_overrides)
    just_flashed = defaults.pop("just_flashed", just_flashed)
    return cm.run_matrix({"port": session.port, "target": "wpc"}, Namespace(**defaults), just_flashed=just_flashed)


def test_run_matrix_walks_every_config_on_a_healthy_board(monkeypatch, fake_repo):
    session = FakeSession("/dev/ttyFAKE")

    passed, failures, _crashes, _flakes = run_board(monkeypatch, fake_repo, session)

    assert failures == []
    assert passed == ["AttackMars_11", "Generic_WPC", "Taxi_L4"]
    assert session.configs_set == passed
    assert session.restored is True


def test_run_matrix_abandons_a_board_that_stops_answering(monkeypatch, fake_repo):
    """The 63-minute failure, in one test.

    The first bench run wrote the same timeout 63 times against a WPC board
    that had wedged one config in. Two consecutive setup failures is enough to
    know the board is gone.
    """
    # Enough configs that abandoning the board leaves some unrun - the point
    # being that we stop rather than time out against every one of them.
    config_dir = fake_repo / "src" / "wpc" / "config"
    for index in range(6):
        write_config(config_dir, f"Filler_L{index}", f"Filler {index}", Adjustments={"Type": 0})

    # Boot 1 is the bundle check and boot 2 is the first config, so the board
    # survives exactly one config before going quiet.
    session = FakeSession("/dev/ttyFAKE", dies_after=2)

    passed, failures, _crashes, _flakes = run_board(monkeypatch, fake_repo, session)

    assert len(passed) == 1
    # A dead board costs at most two attempts per config, each of which may
    # spend a boot repairing the connection and a boot on the config itself -
    # and only MAX_CONSECUTIVE_SETUP_FAILURES configs are attempted at all.
    # The point is the ceiling: nine configs must not cost nine timeouts.
    assert session.boots <= 1 + 4 * cm.MAX_CONSECUTIVE_SETUP_FAILURES
    assert len(passed) + len([f for f in failures if f[0] != "(not run)"]) <= 1 + cm.MAX_CONSECUTIVE_SETUP_FAILURES
    assert any("skipped after" in reason for _config, reason in failures)
    # Every setup failure gets one cheap recovery attempt before we give up.
    assert session.nudges == cm.MAX_CONSECUTIVE_SETUP_FAILURES
    # Teardown still runs, so the next job does not inherit a stranded board.
    assert session.restored is True


def test_run_matrix_keeps_going_after_a_failing_config(monkeypatch, fake_repo):
    """An assertion failure is a result about the config, not about the board."""

    def one_bad_config(_client, _target, config, expected):
        if config == "Generic_WPC":
            raise bench.CheckFailure("board reports game name 'Generic System' - fell back to a generic definition")
        return expected["name"]

    session = FakeSession("/dev/ttyFAKE")
    passed, failures, _crashes, _flakes = run_board(monkeypatch, fake_repo, session, check=one_bad_config)

    assert passed == ["AttackMars_11", "Taxi_L4"]
    assert [config for config, _reason in failures] == ["Generic_WPC"]


def test_run_matrix_stops_at_the_first_failure_when_asked(monkeypatch, fake_repo):
    def always_fails(*_args, **_kwargs):
        raise bench.CheckFailure("board reports game name 'Generic System'")

    session = FakeSession("/dev/ttyFAKE")
    passed, failures, _crashes, _flakes = run_board(monkeypatch, fake_repo, session, check=always_fails, keep_going=False)

    assert passed == []
    assert len(failures) == 1


def test_restore_default_never_raises_when_the_board_is_gone(capsys):
    """Teardown must not throw away results the matrix already produced.

    The first bench run died exactly here: a TimeoutExpired escaped teardown,
    took out the run summary, and skipped the board that had not been touched
    yet.
    """

    class DeadSession:
        port = "/dev/ttyFAKE"
        connection = None

        def wait_for_boot(self):
            raise TimeoutError("board is not coming back")

        def close(self):
            pass

    cm.restore_default(DeadSession(), "wpc")

    assert "::warning::could not restore Generic_WPC" in capsys.readouterr().out


# --------------------------------------------------------------------------
# raw REPL framing
# --------------------------------------------------------------------------


class FakeSerial:
    """Replays a scripted board response and records what was written."""

    def __init__(self, script=b""):
        self.script = bytearray(script)
        self.written = bytearray()

    def read(self, size=1):
        chunk = bytes(self.script[:size])
        del self.script[: len(chunk)]
        return chunk

    @property
    def in_waiting(self):
        return len(self.script)

    def write(self, data):
        self.written.extend(data)
        return len(data)

    def flush(self):
        pass

    def reset_input_buffer(self):
        pass

    def reset_output_buffer(self):
        pass

    def close(self):
        pass


def test_repl_enter_syncs_past_application_output():
    # The board is mid-sentence when we interrupt it, so the banner arrives
    # after whatever it was printing.
    serial = FakeSerial(b"RESOURCE: RAM=69%\r\nTraceback\r\nraw REPL; CTRL-B to exit\r\n>")

    bench.Repl(serial).enter(timeout=1)

    assert bench.CTRL_C in serial.written
    assert bench.CTRL_A in serial.written


def test_repl_enter_reports_the_console_when_the_board_does_not_answer():
    serial = FakeSerial(b"RESOURCE: RAM=69%\r\n")

    with pytest.raises(bench.CheckFailure, match="raw REPL prompt"):
        bench.Repl(serial).enter(timeout=0.2)


def test_repl_keeps_bytes_that_arrive_past_a_marker():
    """The bug that made the first version of this desynchronise.

    A read that syncs on `OK` almost always pulls in the output that follows
    it; discarding that made every later marker arrive at an empty stream.
    """
    repl = bench.Repl(FakeSerial(b"OKGAMENAME=Taxi_L4\x04\x04>"))

    assert repl.read_until(b"OK", 1, "ok") == b""
    assert repl.read_until(bench.CTRL_D, 1, "output") == b"GAMENAME=Taxi_L4"


def test_repl_exec_returns_what_the_snippet_printed():
    serial = FakeSerial(b"OKGAMENAME=Taxi_L4\r\n\x04\x04>")

    output = bench.Repl(serial).exec("print('x')", timeout=1)

    assert "GAMENAME=Taxi_L4" in output
    assert serial.written.endswith(bench.CTRL_D)


def test_repl_exec_surfaces_a_traceback_from_the_board():
    serial = FakeSerial(b"OK\x04Traceback (most recent call last):\r\n  KeyError: nope\x04>")

    with pytest.raises(bench.CheckFailure, match="KeyError: nope"):
        bench.Repl(serial).exec("boom", timeout=1)


def fake_repl(monkeypatch, output):
    class StubRepl:
        def __init__(self, _connection):
            pass

        def enter(self, timeout=None):
            return self

        def exec(self, _code, timeout=None):
            return output

    monkeypatch.setattr(bench, "Repl", StubRepl)


def test_set_game_config_rejects_a_name_the_board_truncated(monkeypatch):
    fake_repl(monkeypatch, "GAMENAME=HarleyDavidson_L\r\n")

    with pytest.raises(bench.CheckFailure, match="16 bytes and this filename is 17"):
        bench.set_game_config(FakeSerial(), "HarleyDavidson_L3")


def test_set_game_config_accepts_a_clean_round_trip(monkeypatch):
    fake_repl(monkeypatch, "GAMENAME=Taxi_L4\r\n")

    bench.set_game_config(FakeSerial(), "Taxi_L4")


def test_write_step_summary_renders_a_table_and_the_failures(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    cm.write_step_summary([({"port": "/dev/ttyACM0", "target": "wpc"}, ["Taxi_L4"], [("AttackMars_11", "boom\nsecond line")])])

    rendered = summary.read_text()
    assert "| `/dev/ttyACM0` | wpc | 2 | 1 | 1 |" in rendered
    assert "**wpc `AttackMars_11`** - boom" in rendered
    assert "second line" not in rendered


def test_write_step_summary_is_a_no_op_outside_actions(monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    cm.write_step_summary([({"port": "/dev/ttyACM0", "target": "wpc"}, [], [])])


# --------------------------------------------------------------------------
# not hanging on a board that has stopped listening
# --------------------------------------------------------------------------


def test_open_serial_always_sets_a_write_timeout(monkeypatch):
    """The bug that hung a bench job for 30 minutes.

    `serial.Serial(timeout=...)` sets the READ timeout only. Without a
    write_timeout, writing to a board that has stopped draining its USB
    endpoint blocks forever - which is precisely the board the recovery tool
    exists to write to.
    """
    opened = {}

    def fake_serial(**kwargs):
        opened.update(kwargs)
        return FakeSerial()

    monkeypatch.setattr(bench.serial, "Serial", fake_serial, raising=False)
    bench.open_serial("/dev/ttyFAKE")

    assert opened["timeout"] == bench.SERIAL_READ_TIMEOUT
    assert opened["write_timeout"] == bench.SERIAL_WRITE_TIMEOUT


def test_serial_write_turns_a_stuck_board_into_an_error(monkeypatch):
    monkeypatch.setattr(bench.serial, "SerialTimeoutException", RuntimeError, raising=False)

    class Deaf:
        def write(self, _data):
            raise RuntimeError("write timed out")

    with pytest.raises(bench.CheckFailure, match="stopped draining its USB endpoint"):
        bench.serial_write(Deaf(), b"\x03", "the board")


def test_repl_never_calls_flush():
    """flush() is tcdrain, which takes no timeout and hangs on the same board.

    Handing the bytes to the kernel is enough; every exchange here is
    synchronised by a read with a deadline instead.
    """
    source = (REPO_ROOT / "dev" / "hil" / "bench.py").read_text()

    assert ".flush()" not in source


def test_time_limit_interrupts_work_that_overruns():
    with pytest.raises(bench.CheckFailure, match="did not finish within"):
        with bench.time_limit(1, "a step that hangs"):
            time.sleep(5)


def test_time_limit_is_invisible_when_work_finishes_in_time():
    with bench.time_limit(5, "quick work"):
        result = 1 + 1

    assert result == 2


def test_time_limit_restores_the_previous_handler():
    import signal

    before = signal.getsignal(signal.SIGALRM)
    with bench.time_limit(5, "quick work"):
        pass

    assert signal.getsignal(signal.SIGALRM) is before


def test_run_matrix_resets_the_board_before_watching_its_first_boot(monkeypatch, fake_repo):
    """The regression that failed all three boards without checking one config.

    The ready marker is printed once per boot. dev/flash.py resets at the end
    of flashing and flashing runs over every board first, so by the time the
    matrix opens a console the board booted minutes ago and the marker is gone.
    Every later boot is triggered by reboot(); the first one has to be
    triggered by start().
    """
    session = FakeSession("/dev/ttyFAKE")

    run_board(monkeypatch, fake_repo, session)

    assert session.starts == 1, "the first boot must be preceded by a reset"


def test_session_start_resets_then_waits(monkeypatch):
    """start() is a reset plus a wait, in that order."""
    order = []
    monkeypatch.setattr(bench, "reset_board", lambda port: order.append(f"reset {port}"))
    monkeypatch.setattr(bench, "wait_for_server", lambda port, timeout=None: (order.append("wait"), (types.SimpleNamespace(close=lambda: None), []))[1])
    monkeypatch.setattr(cm, "prime_usb", lambda _connection: None)
    monkeypatch.setattr(cm, "UsbApiClient", lambda _connection: FakeClient())

    cm.Session("/dev/ttyFAKE").start()

    assert order == ["reset /dev/ttyFAKE", "wait"]


# --------------------------------------------------------------------------
# a boot that crashes rather than one that is slow
# --------------------------------------------------------------------------

# The real WPC console from the bench run that prompted this, trimmed.
CRASHED_BOOT = [
    "Connected to wifi with IP address: 192.168.2.175",
    "----------",
    "Starting server",
    "----------",
    "2021-01-01 00:00:13 [info    ] > starting web server on port 80",
    "Traceback (most recent call last):",
    '  File "main.py", line 1, in <module>',
    '  File "build/wpc/backend.py", line 1, in go',
    '  File "build/wpc/GameStatus.py", line 1, in <module>',
    "ImportError: no module named 'origin'",
    "MicroPython v1.26.0-preview.255.g214d6413d.dirty on 2025-07-19; Raspberry Pi Pico 2 W with RP2350",
    'Type "help()" for more information.',
    ">>> ",
]

HEALTHY_BOOT = [
    "Connected to wifi with IP address: 192.168.2.175",
    "2021-01-01 00:00:13 [info    ] > starting web server on port 80",
    "Server: Loop Forever",
]


class ScriptedConsole:
    """A serial port replaying a boot transcript, one line per readline()."""

    def __init__(self, lines):
        self.lines = list(lines)
        self.closed = False

    def readline(self):
        if not self.lines:
            return b""
        return (self.lines.pop(0) + "\r\n").encode()

    def close(self):
        self.closed = True


def watch_boot(monkeypatch, lines, elapsed=10.0):
    """Run wait_for_server against a scripted console."""
    console = ScriptedConsole(lines)
    monkeypatch.setattr(bench, "open_serial", lambda *a, **k: console)
    monkeypatch.setattr(bench, "SERVER_SETTLE_SECONDS", 0)
    monkeypatch.setattr(bench, "CRASH_MARKER_GRACE", -1)
    return console


def test_a_crashed_boot_fails_immediately_with_the_traceback(monkeypatch):
    """The failure that cost 90s and reported the wrong thing.

    A board that raised on the way up will never print the ready marker, so
    waiting out the budget only delays a failure the console already explains.
    """
    watch_boot(monkeypatch, CRASHED_BOOT)

    with pytest.raises(bench.BootCrash) as caught:
        bench.wait_for_server("/dev/ttyFAKE", timeout=90)

    message = str(caught.value)
    assert "dropped to the REPL" in message
    # The traceback leads, because it is the whole reason to catch this.
    assert "ImportError: no module named 'origin'" in message
    assert "Traceback (most recent call last)" in message
    assert "never reported its web server" not in message


def test_a_healthy_boot_is_unaffected(monkeypatch):
    console = watch_boot(monkeypatch, HEALTHY_BOOT)

    connection, transcript = bench.wait_for_server("/dev/ttyFAKE", timeout=90)

    assert connection is console
    assert "Server: Loop Forever" in transcript[-1]


def test_a_repl_prompt_in_the_first_moments_is_not_a_crash(monkeypatch):
    """Residue from the REPL session that issued the reset is not this boot."""
    watch_boot(monkeypatch, [">>> "] + HEALTHY_BOOT)
    monkeypatch.setattr(bench, "CRASH_MARKER_GRACE", 3600)

    connection, _transcript = bench.wait_for_server("/dev/ttyFAKE", timeout=90)

    assert connection is not None


def test_a_boot_that_is_merely_slow_still_times_out(monkeypatch):
    """Slow is not the same as crashed, and still reports as a timeout."""
    watch_boot(monkeypatch, ["still booting..."])

    with pytest.raises(bench.CheckFailure, match="never reported its web server") as caught:
        bench.wait_for_server("/dev/ttyFAKE", timeout=0.5)

    assert not isinstance(caught.value, bench.BootCrash)


def test_wait_for_boot_retries_once_past_a_crash(monkeypatch):
    """An intermittent crash must not cost a whole board's matrix."""
    attempts = []

    def flaky(_port, timeout=None):
        attempts.append(1)
        if len(attempts) == 1:
            raise bench.BootCrash("crashed on the way up", CRASHED_BOOT)
        return types.SimpleNamespace(close=lambda: None), HEALTHY_BOOT

    monkeypatch.setattr(bench, "wait_for_server", flaky)
    monkeypatch.setattr(bench, "reset_board", lambda _port: None)
    monkeypatch.setattr(cm, "prime_usb", lambda _connection: None)
    monkeypatch.setattr(cm, "UsbApiClient", lambda _connection: FakeClient())

    session = cm.Session("/dev/ttyFAKE")
    session.wait_for_boot()

    assert len(attempts) == 2
    # Recovered, but recorded: a board that only sometimes boots is a fault.
    assert len(session.crashes) == 1


def test_wait_for_boot_gives_up_after_a_second_crash(monkeypatch):
    def always_crashes(_port, timeout=None):
        raise bench.BootCrash("crashed on the way up", CRASHED_BOOT)

    monkeypatch.setattr(bench, "wait_for_server", always_crashes)
    monkeypatch.setattr(bench, "reset_board", lambda _port: None)

    session = cm.Session("/dev/ttyFAKE")
    with pytest.raises(bench.BootCrash):
        session.wait_for_boot()

    assert len(session.crashes) == 2


LOOKUP_CRASH = "dropped to the REPL 6.5s into boot\n      ImportError: no module named 'Time'"


def lookup_crash_setup(monkeypatch, tmp_path, probe, crashes_before_boot):
    """A board whose boots die on a missing module until one finally works."""
    (tmp_path / "Time.mpy").write_text("")
    (tmp_path / "main.py").write_text("")
    attempts = []

    def boot(_port, timeout=None):
        attempts.append(1)
        if len(attempts) <= crashes_before_boot:
            raise bench.BootCrash(LOOKUP_CRASH, CRASHED_BOOT)
        return types.SimpleNamespace(close=lambda: None), HEALTHY_BOOT

    monkeypatch.setattr(bench, "wait_for_server", boot)
    monkeypatch.setattr(bench, "reset_board", lambda _port: None)
    monkeypatch.setattr(bench, "probe_crashed_board", lambda _port, _text: probe)
    monkeypatch.setattr(bench.time, "sleep", lambda _seconds: None)
    return attempts


def test_a_lookup_that_fails_on_a_file_that_is_there_gets_more_boots(monkeypatch, tmp_path):
    """The Pico 2 W burst: the same import failing several boots in a row."""
    attempts = lookup_crash_setup(monkeypatch, tmp_path, ["files 2 Time.mpy main.py", "again ok"], crashes_before_boot=4)
    crashes = []

    bench.boot_and_watch("/dev/ttyFAKE", build_dir=tmp_path, crashes=crashes)

    assert len(attempts) == 5
    assert len(crashes) == 4
    assert "this is the lookup failing, not the build" in crashes[0]
    assert "probe: again ok" in crashes[0]


def test_a_lookup_flake_that_never_clears_still_fails(monkeypatch, tmp_path):
    attempts = lookup_crash_setup(monkeypatch, tmp_path, ["files 2 Time.mpy main.py"], crashes_before_boot=99)

    with pytest.raises(bench.BootCrash):
        bench.boot_and_watch("/dev/ttyFAKE", build_dir=tmp_path)

    assert len(attempts) == bench.LOOKUP_FLAKE_BOOTS


def test_a_module_the_build_really_lost_keeps_the_strict_rule(monkeypatch, tmp_path):
    """Time.mpy is in the build but not on the board: that is a real failure."""
    attempts = lookup_crash_setup(monkeypatch, tmp_path, ["files 1 main.py"], crashes_before_boot=99)

    with pytest.raises(bench.BootCrash):
        bench.boot_and_watch("/dev/ttyFAKE", build_dir=tmp_path)

    assert len(attempts) == bench.OTHER_CRASH_BOOTS


def test_a_board_that_will_not_answer_the_probe_keeps_the_strict_rule(monkeypatch, tmp_path):
    attempts = lookup_crash_setup(monkeypatch, tmp_path, [], crashes_before_boot=99)

    with pytest.raises(bench.BootCrash):
        bench.boot_and_watch("/dev/ttyFAKE", build_dir=tmp_path)

    assert len(attempts) == bench.OTHER_CRASH_BOOTS


def test_the_crash_probe_is_valid_python_and_names_the_module():
    compile(bench.CRASH_PROBE % ("Time",), "probe", "exec")
    compile(bench.CRASH_PROBE % (None,), "probe", "exec")
    assert bench.missing_module(LOOKUP_CRASH) == "Time"
    assert bench.missing_module("OSError: [Errno 2] ENOENT") is None


def test_recovered_crashes_are_reported_not_buried(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    board = {"port": "/dev/ttyACM1", "target": "wpc", "crashes": ["dropped to the REPL 13.0s into boot\n  ImportError"]}
    cm.write_step_summary([(board, ["Taxi_L4"], [])])

    rendered = summary.read_text()
    assert "Boot crashes (recovered by a retry)" in rendered
    assert "**wpc**" in rendered


def test_a_missed_marker_is_recovered_by_asking_the_board(monkeypatch, capsys):
    """The ready marker prints once, so missing it must not read as a dead board.

    Anything that costs us the moment it goes past - a board that booted while
    the next one was still being flashed, a reset we did not trigger - looks
    exactly like a board that never came up. Asking the API tells them apart.
    """
    console = watch_boot(monkeypatch, ["already booted, marker long gone"])
    monkeypatch.setattr(bench, "_server_is_answering", lambda _connection: True)

    connection, _transcript = bench.wait_for_server("/dev/ttyFAKE", timeout=0.5)

    assert connection is console
    assert "ready marker was never seen" in capsys.readouterr().out


def test_a_board_that_answers_nothing_still_fails(monkeypatch):
    watch_boot(monkeypatch, ["nothing useful"])
    monkeypatch.setattr(bench, "_server_is_answering", lambda _connection: False)

    with pytest.raises(bench.CheckFailure, match="never reported its web server"):
        bench.wait_for_server("/dev/ttyFAKE", timeout=0.5)


def test_server_is_answering_reads_the_usb_api(monkeypatch):
    monkeypatch.setattr(bench, "prime_usb", lambda _connection: None)
    monkeypatch.setattr(bench, "UsbApiClient", lambda _c: types.SimpleNamespace(send_and_receive=lambda **kw: {"status": 200, "body": {"version": "1.7.13"}}))

    assert bench._server_is_answering(object()) is True


def test_server_is_answering_is_false_when_the_board_is_silent(monkeypatch):
    monkeypatch.setattr(bench, "prime_usb", lambda _connection: None)

    def times_out(**_kwargs):
        raise TimeoutError("no response")

    monkeypatch.setattr(bench, "UsbApiClient", lambda _c: types.SimpleNamespace(send_and_receive=times_out))

    assert bench._server_is_answering(object()) is False


def test_a_board_that_will_not_reset_gets_the_recovery_steps_and_one_more_try(monkeypatch):
    attempts = []
    repaired = []

    def reset(port):
        attempts.append(port)
        if len(attempts) == 1:
            raise subprocess.TimeoutExpired(cmd="mpremote", timeout=30)

    monkeypatch.setattr(bench, "_reset", reset)
    monkeypatch.setattr(bench, "repair_board", lambda port: repaired.append(port) or "power cycle the hub port")

    bench.reset_board("/dev/ttyFAKE")

    assert len(attempts) == 2
    assert repaired == ["/dev/ttyFAKE"]


def test_a_reset_gives_up_when_recovery_does_not_bring_the_board_back(monkeypatch):
    def always_times_out(_port):
        raise subprocess.TimeoutExpired(cmd="mpremote", timeout=30)

    monkeypatch.setattr(bench, "_reset", always_times_out)
    monkeypatch.setattr(bench, "repair_board", lambda port: None)

    with pytest.raises(bench.CheckFailure, match="stopped answering"):
        bench.reset_board("/dev/ttyFAKE")


def test_each_board_is_flashed_immediately_before_its_own_matrix(monkeypatch, fake_repo, tmp_path):
    """Flashing every board up front is what wedges the ones waiting their turn.

    A board flashed and then left running for the half hour the boards ahead of
    it take is printing into a USB console nothing drains, which is where
    MicroPython deadlocks. Flashed here, it runs for seconds before we talk
    to it.
    """
    flashed = []
    monkeypatch.setattr(cm.bench, "write_bench_config", lambda board, workdir: tmp_path / "config.json")
    monkeypatch.setattr(cm.bench, "flash", lambda target, port, build_dir, config: flashed.append((target, port)))

    cm.flash_before_matrix({"target": "wpc", "port": "/dev/ttyACM1"}, tmp_path)

    assert flashed == [("wpc", "/dev/ttyACM1")]


# --------------------------------------------------------------------------
# one wedged board must not abort the whole bench
# --------------------------------------------------------------------------


def test_probe_recovers_a_board_that_hangs_then_answers(monkeypatch):
    """A drain is the remedy for a board blocked on its own undrained output."""
    calls = []
    drained = []

    def hangs_once(*args, timeout=None):
        calls.append(args)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd="mpremote", timeout=30)
        return types.SimpleNamespace(returncode=0, stdout="df13a50c13958980", stderr="")

    monkeypatch.setattr(bench, "mpremote", hangs_once)
    monkeypatch.setattr(bench, "drain_port", lambda port, **kw: drained.append(port))

    board = bench.probe("/dev/ttyACM2")

    assert board["responsive"] is True
    assert board["chip_id"] == "df13a50c13958980"
    assert drained == ["/dev/ttyACM2"]


def test_probe_reports_a_board_that_never_answers(monkeypatch):
    """The survey completes rather than raising - it is one board's problem.

    A board left wedged by an earlier run took out the next run inside
    inventory, before a single config was checked.
    """

    def always_hangs(*_args, timeout=None):
        raise subprocess.TimeoutExpired(cmd="mpremote", timeout=30)

    monkeypatch.setattr(bench, "mpremote", always_hangs)
    monkeypatch.setattr(bench, "drain_port", lambda port, **kw: None)

    board = bench.probe("/dev/ttyACM2")

    assert board["responsive"] is False
    assert board["chip_id"] is None


def test_resolve_targets_refuses_to_flash_a_board_that_will_not_talk():
    boards = [{"port": "/dev/ttyACM0", "chip_id": "aaa", "system": "sys11", "responsive": True}, {"port": "/dev/ttyACM2", "chip_id": None, "system": None, "responsive": False}]

    with pytest.raises(bench.CheckFailure, match="not answering: /dev/ttyACM2"):
        bench.resolve_targets(boards, {"aaa": "sys11"})


def test_a_config_that_fails_once_and_passes_is_the_board_not_the_config(monkeypatch, fake_repo):
    """ "Broken config" and "flaky board" look identical on one attempt.

    They need opposite responses, so the matrix asks twice. This board fails
    Generic_WPC once and passes it on the retry - the WPC board on the bench
    does exactly this, raising ENOENT on files that exist.
    """
    seen = []

    def flaky_once(_client, _target, config, expected):
        seen.append(config)
        if config == "Generic_WPC" and seen.count("Generic_WPC") == 1:
            raise bench.CheckFailure("/api/leaders returned 500, expected 200")
        return expected["name"]

    session = FakeSession("/dev/ttyFAKE")
    passed, failures, _crashes, flakes = run_board(monkeypatch, fake_repo, session, check=flaky_once)

    # Counted as a pass, because the config is fine...
    assert "Generic_WPC" in passed
    assert failures == []
    # ...but never silently: the flake is reported against the board.
    assert [config for config, _reason in flakes] == ["Generic_WPC"]
    assert "500" in flakes[0][1]


@pytest.mark.parametrize("error", [OSError("Write timeout"), bench.CheckFailure("timed out writing")])
def test_a_dead_usb_link_gets_the_retry_after_a_reconnect(monkeypatch, fake_repo, error):
    """A write timeout says nothing about the config, so it must not fail the run on its own."""
    session = FakeSession("/dev/ttyFAKE")
    seen = []

    def link_dies_once(_client, _target, config, expected):
        seen.append(config)
        if config == "Generic_WPC" and seen.count(config) == 1:
            raise error
        return expected["name"]

    passed, failures, _crashes, flakes = run_board(monkeypatch, fake_repo, session, check=link_dies_once)

    assert "Generic_WPC" in passed
    assert failures == []
    assert flakes == [("Generic_WPC", str(error))]
    # The bundle check, each config, and the retry's reconnect and reboot.
    assert session.boots == 1 + len(passed) + 2


def test_a_config_that_fails_twice_is_a_real_failure(monkeypatch, fake_repo):
    def always_fails(_client, _target, config, expected):
        if config == "Generic_WPC":
            raise bench.CheckFailure("board reports game name 'Generic System'")
        return expected["name"]

    session = FakeSession("/dev/ttyFAKE")
    passed, failures, _crashes, flakes = run_board(monkeypatch, fake_repo, session, check=always_fails)

    assert [config for config, _reason in failures] == ["Generic_WPC"]
    assert flakes == []
    assert "Generic_WPC" not in passed


def test_flaky_configs_are_reported_in_the_job_summary(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    board = {"port": "/dev/ttyACM1", "target": "wpc", "crashes": [], "flakes": [("Congo_21", "/api/leaders returned 500, expected 200")]}
    cm.write_step_summary([(board, ["Congo_21"], [])])

    rendered = summary.read_text()
    assert "Flaky (failed once, passed on retry" in rendered
    assert "**wpc `Congo_21`**" in rendered


def test_a_freshly_flashed_board_is_not_reset_again(monkeypatch, fake_repo):
    """dev/flash.py already reset it, so it is mid-boot.

    Resetting again lands on top of that boot while the firmware is still
    reading its freshly written filesystem. sys11 wedged in exactly that
    window - flashed successfully, then refusing a reset seconds later.
    """
    session = FakeSession("/dev/ttyFAKE")

    run_board(monkeypatch, fake_repo, session, just_flashed=True)

    assert session.start_resets == [False]


def test_a_board_we_did_not_flash_is_reset_first(monkeypatch, fake_repo):
    """--skip-flash means nobody triggered a boot, so we have to."""
    session = FakeSession("/dev/ttyFAKE")

    run_board(monkeypatch, fake_repo, session, just_flashed=False)

    assert session.start_resets == [True]


# --------------------------------------------------------------------------
# a board that stops talking is repaired, not written off
# --------------------------------------------------------------------------


class QuietingSerial:
    """A port that hands over a backlog in mouthfuls, then falls silent."""

    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.written = []
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.chunks[0]) if self.chunks else 0

    def read(self, _size):
        return self.chunks.pop(0) if self.chunks else b""

    def write(self, data):
        self.written.append(data)

    def close(self):
        self.closed = True


def test_read_until_quiet_keeps_reading_while_the_board_is_still_printing(monkeypatch):
    """Three seconds catches the first mouthful and calls a live board dead.

    /dev/ttyACM0 was written off after a drain of 63 bytes; the next step in
    the same job read it with `cat` and got a healthy running server.
    """
    connection = QuietingSerial([b"RESOURCE: ", b"RAM=71%", b"Server: Check Wifi"])

    drained = bench.read_until_quiet(connection, budget=30, quiet=0)

    assert drained == len(b"RESOURCE: RAM=71%Server: Check Wifi")
    assert connection.chunks == []


def test_read_until_quiet_stops_once_the_port_has_been_silent(monkeypatch):
    """A port with nothing to say costs `quiet`, not the whole budget."""
    connection = QuietingSerial([])
    started = time.monotonic()

    assert bench.read_until_quiet(connection, budget=30, quiet=0.05) == 0
    assert time.monotonic() - started < 5


def test_drain_port_interrupts_only_after_it_has_read(monkeypatch):
    """The Ctrl-C is useless until the read has unblocked the firmware.

    A board blocked writing to stdout is not reading stdin either, so writing
    first just times out against the wedge we are trying to clear.
    """
    order = []

    class Recorder(QuietingSerial):
        def read(self, size):
            chunk = super().read(size)
            if chunk:
                order.append("read")
            return chunk

        def write(self, data):
            order.append("write")
            super().write(data)

    connection = Recorder([b"backlog"])
    monkeypatch.setattr(bench, "open_serial", lambda port, **kw: connection)
    monkeypatch.setattr(bench, "DRAIN_QUIET_SECONDS", 0.05)

    assert bench.drain_port("/dev/ttyFAKE", seconds=5) == (len(b"backlog"), True)
    assert order[0] == "read"
    assert "write" in order
    assert connection.closed


def test_interrupt_board_reports_a_board_that_will_not_accept_input(monkeypatch):
    """Talking but not listening is a diagnosis, not a reason to keep writing.

    Both callers drain to quiet before interrupting, and reading is the remedy
    for the wedge where the write times out because the firmware is blocked on
    stdout. A write that still times out after that means the board is
    producing output happily and simply never services what we send it -
    /dev/ttyACM0 sat in exactly that state for three runs. Another five-second
    write only spends five more seconds saying so.
    """
    attempts = []

    class Deaf(QuietingSerial):
        def write(self, data):
            attempts.append(data)
            raise bench.serial.SerialTimeoutException("blocked")

    assert bench.interrupt_board(Deaf([]), "/dev/ttyFAKE") is False
    assert len(attempts) == 1


def test_interrupt_board_reports_a_board_that_takes_the_ctrl_c(monkeypatch):
    connection = QuietingSerial([])

    assert bench.interrupt_board(connection, "/dev/ttyFAKE") is True
    assert connection.written == [bench.CTRL_C]


def test_a_session_whose_boot_failed_is_repaired_before_the_next_config(monkeypatch):
    """One exhausted boot must not poison every config after it.

    The WPC board crashed on boot twice for one config, and from there the
    retry failed instantly and the next config failed in 0.0s - both blamed on
    a board that came back on its own moments later.
    """
    drained = []
    resets = []

    session = cm.Session("/dev/ttyFAKE")
    monkeypatch.setattr(cm, "drain_port", lambda port, **kw: drained.append(port))
    monkeypatch.setattr(bench, "reset_board", lambda port: resets.append(port))
    monkeypatch.setattr(bench, "wait_for_server", lambda port, timeout=None: (types.SimpleNamespace(close=lambda: None), []))
    monkeypatch.setattr(cm, "prime_usb", lambda _connection: None)
    monkeypatch.setattr(cm, "UsbApiClient", lambda _connection: FakeClient())

    assert session.connection is None
    client = session.ensure_connected()

    assert client is not None
    assert session.connection is not None
    assert drained == ["/dev/ttyFAKE"]
    assert resets == ["/dev/ttyFAKE"]


def test_ensure_connected_leaves_a_live_session_alone(monkeypatch):
    """It repairs a lost connection; it does not add a boot to every config."""
    session = cm.Session("/dev/ttyFAKE")
    session.connection = types.SimpleNamespace(close=lambda: None)
    session.client = FakeClient()

    def fail(*_args, **_kwargs):
        raise AssertionError("a connected session must not be reset")

    monkeypatch.setattr(cm, "drain_port", fail)
    monkeypatch.setattr(bench, "reset_board", fail)

    assert session.ensure_connected() is session.client


def test_boards_run_in_parallel_and_each_log_comes_back_whole(monkeypatch, tmp_path, capsys):
    def fake_check_board(b, args, workdir):
        time.sleep(3)
        print(f"checking {b['target']}", flush=True)
        if b["target"] == "wpc":
            return [], [("Taxi_L4", "booted the wrong game")], [], []
        return ["Generic"], [], [], [("Flaky_1", "first boot timed out")]

    monkeypatch.setattr(cm, "check_board", fake_check_board)
    boards = [{"port": "/dev/a", "target": "sys11"}, {"port": "/dev/b", "target": "wpc"}]

    started = time.monotonic()
    results = cm.check_boards_in_parallel(boards, Namespace(), tmp_path)
    # One after another would take 6s; the parent polls every 2s.
    assert time.monotonic() - started < 5.5

    by_target = {board["target"]: (board, passed, failures) for board, passed, failures in results}
    assert by_target["sys11"][1] == ["Generic"]
    assert by_target["sys11"][0]["flakes"] == [("Flaky_1", "first boot timed out")]
    assert by_target["wpc"][2] == [("Taxi_L4", "booted the wrong game")]
    out = capsys.readouterr().out
    assert "checking sys11" in out and "checking wpc" in out


def test_a_board_process_that_dies_is_reported_not_lost(monkeypatch, tmp_path):
    def dies(b, args, workdir):
        import os

        os._exit(3)

    monkeypatch.setattr(cm, "check_board", dies)
    results = cm.check_boards_in_parallel([{"port": "/dev/a", "target": "sys11"}, {"port": "/dev/b", "target": "wpc"}], Namespace(), tmp_path)
    assert len(results) == 2
    for _board, passed, failures in results:
        assert passed == []
        assert "exit code 3" in failures[0][1]


def test_the_runs_plan_picks_the_configs_and_the_boards(fake_repo, monkeypatch):
    monkeypatch.setenv("HIL_PLAN", json.dumps({"run": True, "depth": "lite", "reason": "", "targets": {"wpc": ["Taxi_L4", "NotInTheBuild"]}}))

    names, _configs = cm.select_configs("wpc", Namespace(configs=None, limit=None))

    assert names == ["Taxi_L4"]
    assert bench.selected_targets() == {"wpc"}
    assert bench.selected_targets(["sys11"]) == {"sys11"}


def test_a_run_for_one_board_does_not_fail_on_another_being_absent(monkeypatch):
    monkeypatch.delenv("VECTOR_HIL_REQUIRED_TARGETS", raising=False)
    boards = [{"target": "wpc", "port": "/dev/ttyACM0"}]

    assert bench.check_bench_complete(boards, {"wpc"}) == []
    assert "sys11" in bench.check_bench_complete(boards, None)


def test_boards_checked_at_once_keep_their_logs_apart(capsys):
    def work(board):
        bench.group(f"check {board['target']}")
        bench.log(f"line from {board['target']}")
        time.sleep(0.05 if board["target"] == "wpc" else 0)
        bench.endgroup()
        if board["target"] == "sys11":
            raise bench.CheckFailure("sys11 is broken")

    boards = [{"target": "wpc", "port": "a"}, {"target": "sys11", "port": "b"}]
    errors = bench.each_board_at_once(boards, work)

    out = capsys.readouterr().out
    assert list(errors) == ["b"]
    assert out.index("::group::check sys11") < out.index("line from sys11") < out.index("::group::check wpc") < out.index("line from wpc")


def test_time_limit_does_nothing_off_the_main_thread():
    # Recovery uses it, and recovery now also runs from the stages that check
    # every board at once, each in its own thread.
    import threading

    errors = []

    def work():
        try:
            with bench.time_limit(5, "a step"):
                pass
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()

    assert errors == []


def test_an_inner_time_limit_hands_the_outer_one_back():
    import signal

    with bench.time_limit(100, "outer"):
        with bench.time_limit(5, "inner"):
            pass
        remaining = signal.alarm(0)

    assert 90 <= remaining <= 100


def test_a_port_that_left_usb_ends_the_wait_early(monkeypatch):
    """Not the full boot timeout for a board that lost power."""

    def no_port(_port, **_kw):
        raise OSError("No such file or directory")

    monkeypatch.setattr(bench, "open_serial", no_port)
    monkeypatch.setattr(bench, "PORT_GONE_SECONDS", 0.2)
    real_sleep = time.sleep
    monkeypatch.setattr(bench.time, "sleep", lambda _s: real_sleep(0.05))

    started = time.monotonic()
    with pytest.raises(bench.BoardGone, match="dropped off USB"):
        bench.wait_for_server("/dev/serial/by-id/not-there", timeout=60)
    assert time.monotonic() - started < 5


def test_a_board_that_left_usb_is_recovered_once_and_watched_again(monkeypatch):
    calls = []

    def boot(_port, timeout=None):
        calls.append("wait")
        if calls.count("wait") == 1:
            raise bench.BoardGone("gone")
        return "connection", []

    monkeypatch.setattr(bench, "wait_for_server", boot)
    monkeypatch.setattr(bench, "repair_board", lambda _port: calls.append("repair") or "power cycle the hub port")
    monkeypatch.setattr(bench, "reset_board", lambda _port: calls.append("reset"))
    monkeypatch.setattr(bench, "summary", lambda _line: None)

    assert bench.boot_and_watch("/dev/ttyFAKE") == ("connection", [])
    assert calls == ["wait", "repair", "reset", "wait"]


def test_a_board_that_keeps_leaving_usb_fails(monkeypatch):
    def boot(_port, timeout=None):
        raise bench.BoardGone("gone")

    monkeypatch.setattr(bench, "wait_for_server", boot)
    monkeypatch.setattr(bench, "repair_board", lambda _port: "power cycle the hub port")
    monkeypatch.setattr(bench, "reset_board", lambda _port: None)
    monkeypatch.setattr(bench, "summary", lambda _line: None)

    with pytest.raises(bench.BoardGone):
        bench.boot_and_watch("/dev/ttyFAKE")


def test_boards_left_out_of_a_run_are_started_again(monkeypatch):
    """The survey stops every board's app; a --target run must not leave the others stopped."""
    boards = [{"port": "/dev/a", "chip_id": "aa", "responsive": True}, {"port": "/dev/b", "chip_id": "bb", "responsive": True}]
    resets = []
    monkeypatch.setattr(bench, "ensure_tools_on_path", lambda: None)
    monkeypatch.setitem(sys.modules, "trench_coat", types.SimpleNamespace(rescue_bootsel=lambda *_a: None))
    monkeypatch.setattr(bench, "inventory", lambda _map: boards)
    monkeypatch.setattr(bench, "resolve_targets", lambda bs, _map: [dict(b, target=t) for b, t in zip(bs, ("wpc", "sys11"))])
    monkeypatch.setattr(bench, "check_bench_complete", lambda _boards, _only: [])
    monkeypatch.setattr(bench, "_reset", resets.append)
    monkeypatch.delenv("VECTOR_HIL_TARGETS", raising=False)

    chosen, _missing, _map = bench.prepare_bench(["wpc"])

    assert [b["target"] for b in chosen] == ["wpc"]
    assert resets == ["/dev/b"]
