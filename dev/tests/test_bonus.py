"""End of ball bonus in the live game state (common/GameEvents.read_bonus).

Runs the board's GameStatus and GameEvents under CPython with its imports stood in, against
a real config's Bonus section.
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
    ram = bytearray(1024)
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
    config = json.loads((REPO_ROOT / "src/classic/config/Supersonic_10.json").read_text(encoding="utf-8"))
    state.gdata = {"Bonus": config["Bonus"]}
    return types.SimpleNamespace(status=module, events=sys.modules["GameEvents"], ram=ram, in_play=in_play, state=state)


def test_bonus_and_multiplier(game):
    game.ram[0x11] = 6  # six bonus steps
    game.ram[0x208] = 0x7F  # no multiplier lamp lit
    assert game.events.read_bonus(game.state.gdata["Bonus"]) == (6000, 1)
    game.ram[0x208] = 0xBF  # 2x lamp lit (0 = lit)
    assert game.events.read_bonus(game.state.gdata["Bonus"]) == (6000, 2)
    game.ram[0x208] = 0x0F  # every lamp lit: the game's own order says 2x
    assert game.events.read_bonus(game.state.gdata["Bonus"]) == (6000, 2)
    game.ram[0x208] = 0xE0  # only 5x lit
    assert game.events.read_bonus(game.state.gdata["Bonus"]) == (6000, 5)


def test_report_has_bonus_only_during_a_game(game):
    game.ram[0x11] = 3
    game.ram[0x208] = 0xDF  # 3x
    report = game.status.game_report()
    assert (report["Bonus"], report["BonusX"]) == (3000, 3)
    game.in_play["GameActive"] = False
    assert "Bonus" not in game.status.game_report()


def test_no_bonus_section(game):
    game.state.gdata = {}
    assert "Bonus" not in game.status.game_report()


def load_bonus(path):
    return json.loads((REPO_ROOT / path).read_text(encoding="utf-8"))["Bonus"]


def test_elvira_count_plus_one(game):
    bonus = load_bonus("src/sys11/config/Elvira_LA2.json")
    game.ram[0x106] = 0  # a new ball: 1,000
    game.ram[0x12D] = 0
    assert game.events.read_bonus(bonus) == (1000, 1)
    game.ram[0x106] = 9
    game.ram[0x12D] = 3
    assert game.events.read_bonus(bonus) == (10000, 4)
    game.ram[0x12D] = 6  # the game counts higher but pays 5x at most
    assert game.events.read_bonus(bonus) == (10000, 5)


def test_pinbot_bcd_value(game):
    bonus = load_bonus("src/sys11/config/Pinbot_V2.json")
    game.ram[0xD7:0xDA] = bytes((0x00, 0x01, 0x20))  # BCD 000120 hundreds
    game.ram[0x11] = 0x00
    assert game.events.read_bonus(bonus) == (12000, 1)
    game.ram[0x11] = 0x03  # 2x and 3x lamps lit
    assert game.events.read_bonus(bonus) == (12000, 3)
    game.ram[0x11] = 0x0F
    assert game.events.read_bonus(bonus) == (12000, 5)


def test_game_show_multiplier_number(game):
    bonus = load_bonus("src/sys11/config/GameShow_LA3.json")
    game.ram[0xE7:0xEA] = bytes((0x00, 0x02, 0x50))  # 25,000
    game.ram[0x10] = 0x84  # multiplier 1 in bits 2-5, other lamps on
    assert game.events.read_bonus(bonus) == (25000, 1)
    game.ram[0x10] = 0x94  # 5
    assert game.events.read_bonus(bonus) == (25000, 5)


@pytest.mark.parametrize(
    "title, count, lamp, value, paid",
    [
        # paid out by the game in PinMAME: count byte and lamp set, ball drained
        ("StrikeSpares_16", 13, 0x20B, 0xBF, 65000),
        ("StarTrek_11", 7, 0x203, 0x5F, 21000),
        ("HarlemGlobe_07", 34, 0x20B, 0xFF, 34000),
        ("Viking_05", 24, 0x203, 0x7F, 120000),
        ("Pinball_1", 13, 0x20B, 0xBF, 260000),
        ("Stingray_1", 7, 0x20B, 0x7F, 210000),
        ("Stars_1", 13, 0x20B, 0xBF, 26000),
    ],
)
def test_classics_match_what_the_game_paid(game, title, count, lamp, value, paid):
    for adr in range(0x200, 0x210):
        game.ram[adr] = 0xFF  # lamps out
    game.ram[0x11] = count
    game.ram[lamp] = value
    bonus, multiplier = game.events.read_bonus(load_bonus(f"src/classic/config/{title}.json"))
    assert bonus * multiplier == paid
