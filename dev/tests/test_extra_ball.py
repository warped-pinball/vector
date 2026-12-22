"""Extra balls waiting in the live game state (common/GameEvents.add_to_report).

Runs the board's GameStatus and GameEvents under CPython with its imports stood in, against
real configs' ExtraBall sections.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def game(monkeypatch):
    ram = bytearray(0x2000)
    state = types.SimpleNamespace(game_status={}, gdata={}, gameCounter=0, active_format={})
    in_play = {"GameActive": True}
    stubs = {
        "DataMapper": types.SimpleNamespace(get_in_play_data=lambda: dict(in_play), get_modes=lambda: {}),
        "SharedState": state,
        "logger": types.SimpleNamespace(logger_instance=types.SimpleNamespace(log=print)),
        "origin": types.SimpleNamespace(push_game_state=lambda report: None, send_origin_message=lambda kind, data=None: None),
        "micropython": types.SimpleNamespace(const=lambda value: value),
        "SPI_DataStore": types.SimpleNamespace(read_record=lambda name, index=0: {"other": 0}, write_record=lambda name, record, index=0: None),
        "Shadow_Ram_Definitions": types.SimpleNamespace(shadowRam=ram),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(REPO_ROOT / "src" / "common"))
    monkeypatch.delitem(sys.modules, "GameEvents", raising=False)
    spec = importlib.util.spec_from_file_location("GameStatus", REPO_ROOT / "src/common/GameStatus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return types.SimpleNamespace(status=module, ram=ram, in_play=in_play, state=state)


def config(path):
    return json.loads((REPO_ROOT / path).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "path, address",
    [
        # proven in PinMAME: set mid ball, drained, same ball again
        ("src/sys11/config/Elvira_LA2.json", 0xB6),
        ("src/sys11/config/GameShow_LA3.json", 0xAD),
        ("src/sys11/config/Pinbot_V2.json", 0xB0),
        ("src/wpc/config/AttackMars_11.json", 0x3B7),
        ("src/sys11/config/Comet.json", 0xD1),
        ("src/whitestar/config/Monopoly_303.json", 0x2D1),
        ("src/whitestar/config/Godzilla_205.json", 0x20D),
    ],
)
def test_proven_addresses(path, address):
    assert config(path)["ExtraBall"] == {"Type": 1, "Address": address}


def test_report_counts_extra_balls_during_a_game(game):
    game.state.gdata = {"ExtraBall": config("src/sys11/config/Elvira_LA2.json")["ExtraBall"]}
    assert game.status.game_report()["ExtraBalls"] == 0
    game.ram[0xB6] = 2
    assert game.status.game_report()["ExtraBalls"] == 2
    game.in_play["GameActive"] = False
    assert "ExtraBalls" not in game.status.game_report()


def test_shoot_again_lamp(game):
    """Bally: the Shoot Again lamp, a lamp bit that reads 0 while lit."""
    section = config("src/classic/config/Supersonic_10.json")["ExtraBall"]
    assert section == {"Type": 2, "Address": 0x20A, "Mask": 0x10}
    game.state.gdata = {"ExtraBall": section}
    game.ram[0x20A] = 0x7F  # credit lamp lit, Shoot Again out
    assert game.status.game_report()["ExtraBalls"] == 0
    game.ram[0x20A] = 0x6F  # Shoot Again lit
    assert game.status.game_report()["ExtraBalls"] == 1


def test_stern_shoot_again_flag(game):
    """Stern MPU-200: the shoot again flag, a bit that reads 1 while set."""
    section = config("src/classic/config/Seawitch_1.json")["ExtraBall"]
    assert section == {"Type": 3, "Address": 0x1E, "Mask": 0x01}
    game.state.gdata = {"ExtraBall": section}
    game.ram[0x1E] = 0x30
    assert game.status.game_report()["ExtraBalls"] == 0
    game.ram[0x1E] = 0x31
    assert game.status.game_report()["ExtraBalls"] == 1


@pytest.mark.parametrize("gdata", [{}, {"ExtraBall": {"Type": 0}}])
def test_no_extra_ball_section(game, gdata):
    game.state.gdata = gdata
    assert "ExtraBalls" not in game.status.game_report()


def test_rules_hold_in_every_config():
    """System 11 keeps the count 3 bytes above PlayerUp, WPC 2 (the ROM finders' rule)."""
    for system, gap in (("sys11", 3), ("wpc", 2)):
        for path in sorted((REPO_ROOT / "src" / system / "config").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            extra = data.get("ExtraBall", {})
            player_up = data.get("InPlay", {}).get("PlayerUp")
            if extra.get("Type") == 1 and isinstance(player_up, int) and path.stem != "Taxi_L4":
                assert extra["Address"] == player_up + gap, path.name
