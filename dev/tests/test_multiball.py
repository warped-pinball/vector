"""Balls in play in the live game state (common/GameStatus.game_report).

Runs the board's GameStatus under CPython with its imports stood in, against
real configs' Multiball sections.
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
        "origin": types.SimpleNamespace(push_game_state=lambda report: None),
        "Shadow_Ram_Definitions": types.SimpleNamespace(shadowRam=ram),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("GameStatus", REPO_ROOT / "src/common/GameStatus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return types.SimpleNamespace(status=module, ram=ram, in_play=in_play, state=state)


def config(path):
    return json.loads((REPO_ROOT / path).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "path, trough",
    [
        # proven in PinMAME: the trough count followed the simulated trough
        ("src/wpc/config/AttackMars_11.json", 0x825),
        ("src/wpc/config/Medeival_L4.json", 0x8FE),
    ],
)
def test_proven_addresses(path, trough):
    section = config(path)["Multiball"]
    assert section["Type"] == 1
    assert (section["Trough"], section["Held"], section["Max"]) == (trough, trough - 4, trough + 1)


def test_report_counts_balls_in_play_during_a_game(game):
    section = config("src/wpc/config/AttackMars_11.json")["Multiball"]
    game.state.gdata = {"Multiball": section}
    game.ram[section["Installed"]] = 4
    game.ram[section["Max"]] = 4
    game.ram[section["Trough"]] = 3
    assert game.status.game_report()["BallsInPlay"] == 1
    game.ram[section["Trough"]] = 1
    assert game.status.game_report()["BallsInPlay"] == 3
    # a ball held in a lock is not in play
    game.ram[section["Held"]] = 1
    assert game.status.game_report()["BallsInPlay"] == 2
    # never below 0, and no more than the trough can hold are installed
    game.ram[section["Trough"]] = 4
    assert game.status.game_report()["BallsInPlay"] == 0
    game.ram[section["Installed"]] = 6
    game.ram[section["Trough"]], game.ram[section["Held"]] = 2, 0
    assert game.status.game_report()["BallsInPlay"] == 2
    game.in_play["GameActive"] = False
    assert "BallsInPlay" not in game.status.game_report()


@pytest.mark.parametrize("gdata", [{}, {"Multiball": {"Type": 0}}])
def test_no_multiball_section(game, gdata):
    game.state.gdata = gdata
    assert "BallsInPlay" not in game.status.game_report()


def test_wpc_layout_holds_in_every_config():
    """The WPC system routine keeps held at trough - 4 and the cap at trough + 1."""
    found = 0
    for path in sorted((REPO_ROOT / "src/wpc/config").glob("*.json")):
        section = json.loads(path.read_text(encoding="utf-8")).get("Multiball", {})
        if section.get("Type") == 1:
            found += 1
            assert section["Held"] == section["Trough"] - 4, path.name
            assert section["Max"] == section["Trough"] + 1, path.name
            assert 0x1E00 <= section["Installed"] < 0x2000, path.name
    assert found > 50
