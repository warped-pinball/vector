"""End of ball bonus in the live game state (the board's DataMapper.add_game_events).

Runs GameStatus and GameEvents on each hardware's own DataMapper under CPython (the game fixture), against
a real config's Bonus section.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def bonus(game, path=None):
    """(bonus before the multiplier, multiplier) from the live game state; path picks the title first"""
    if path:
        game.state.gdata = {"Bonus": game.load(path)["Bonus"]}
    report = game.status.game_report()
    return report["Bonus"], report["BonusX"]


_SUPERSONIC = "src/classic/config/Supersonic_10.json"


def test_bonus_and_multiplier(game):
    game.ram[0x11] = 6  # six bonus steps
    game.ram[0x208] = 0x7F  # no multiplier lamp lit
    assert bonus(game, _SUPERSONIC) == (6000, 1)
    game.ram[0x208] = 0xBF  # 2x lamp lit (0 = lit)
    assert bonus(game) == (6000, 2)
    game.ram[0x208] = 0x0F  # every lamp lit: the game's own order says 2x
    assert bonus(game) == (6000, 2)
    game.ram[0x208] = 0xE0  # only 5x lit
    assert bonus(game) == (6000, 5)


def test_report_has_bonus_only_during_a_game(game):
    game.state.gdata = {"Bonus": game.load(_SUPERSONIC)["Bonus"]}
    game.ram[0x11] = 3
    game.ram[0x208] = 0xDF  # 3x
    report = game.status.game_report()
    assert (report["Bonus"], report["BonusX"]) == (3000, 3)
    game.in_play["GameActive"] = False
    assert "Bonus" not in game.status.game_report()


def test_no_bonus_section(game):
    game.state.gdata = {}
    assert "Bonus" not in game.status.game_report()


def test_elvira_count_plus_one(game):
    path = "src/sys11/config/Elvira_LA2.json"
    game.ram[0x106] = 0  # a new ball: 1,000
    game.ram[0x12D] = 0
    assert bonus(game, path) == (1000, 1)
    game.ram[0x106] = 9
    game.ram[0x12D] = 3
    assert bonus(game) == (10000, 4)
    game.ram[0x12D] = 6  # the game counts higher but pays 5x at most
    assert bonus(game) == (10000, 5)


def test_pinbot_bcd_value(game):
    path = "src/sys11/config/Pinbot_V2.json"
    game.ram[0xD7:0xDA] = bytes((0x00, 0x01, 0x20))  # BCD 000120 hundreds
    game.ram[0x11] = 0x00
    assert bonus(game, path) == (12000, 1)
    game.ram[0x11] = 0x03  # 2x and 3x lamps lit
    assert bonus(game) == (12000, 3)
    game.ram[0x11] = 0x0F
    assert bonus(game) == (12000, 5)


def test_game_show_multiplier_number(game):
    path = "src/sys11/config/GameShow_LA3.json"
    game.ram[0xE7:0xEA] = bytes((0x00, 0x02, 0x50))  # 25,000
    game.ram[0x10] = 0x84  # multiplier 1 in bits 2-5, other lamps on
    assert bonus(game, path) == (25000, 1)
    game.ram[0x10] = 0x94  # 5
    assert bonus(game) == (25000, 5)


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
    value, multiplier = bonus(game, f"src/classic/config/{title}.json")
    assert value * multiplier == paid
