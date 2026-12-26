"""Balls in play in the live game state (the board's DataMapper.add_game_events).

Runs GameStatus and GameEvents on each hardware's own DataMapper under CPython (the game fixture), against
real configs' Multiball sections.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def config(path):
    return json.loads((REPO_ROOT / path).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "path, trough",
    [
        # proven in PinMAME: the trough count followed the simulated trough
        ("src/wpc/config/AttackMars_11.json", 0x825),
        ("src/wpc/config/AttackMars_113b.json", 0x828),
        ("src/wpc/config/Medeival_L4.json", 0x8FE),
    ],
)
def test_proven_addresses(path, trough):
    section = config(path)["Multiball"]
    assert section["Type"] == 1
    assert (section["Trough"], section["Held"], section["Max"]) == (trough, trough - 4, trough + 1)


def test_report_counts_balls_in_play_during_a_game(game):
    section = game.load("src/wpc/config/AttackMars_11.json")["Multiball"]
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


def close(ram, section, switches):
    """Set the OS switch state for these switches, clear the other Out ones."""
    for n in section["Out"]:
        ram[section["Address"] + (n - 1) // 8] &= ~(1 << ((n - 1) % 8))
    for n in switches:
        ram[section["Address"] + (n - 1) // 8] |= 1 << ((n - 1) % 8)


@pytest.mark.parametrize(
    "path, address, trough",
    [
        # switch state address proven in PinMAME: closing switch 11 set bit 2 one byte in
        ("src/whitestar/config/Monopoly_303.json", 0x45, [11, 12, 13, 14]),
        ("src/sys11/config/DrDude_L1.json", 0x3E, [10, 11, 12, 13]),
        ("src/sys11/config/Pinbot_V2.json", 0x42, [16, 17, 18]),
        ("src/data_east/config/JurassicPark_513.json", 0x40, [9, 10, 11, 12, 13, 14, 15]),
        # older WPC system code has no ball count; the OS switch state, proven in PinMAME
        # (matrix position (column-1)*8 + row: switch 15 is 5, 41 is 25)
        ("src/wpc/config/FishTales_L4.json", 0x20, [5, 6, 7, 8]),
        ("src/wpc/config/FishTales_L5.json", 0x20, [5, 6, 7, 8]),
        # the jugglers (56, 57) hold Hurricane's locked balls
        ("src/wpc/config/Hurricane_L2.json", 0x23, [5, 6, 7, 8, 38, 39]),
        ("src/wpc/config/Dracula_L1.json", 0x22, [25, 26, 27, 28, 32]),
        # Classics: raw switch state, proven in PinMAME (game starts or serves only with these closed)
        ("src/classic/config/Catacomb_1.json", 0x3A, [33, 34, 35]),
        ("src/classic/config/Orbitor1_1.json", 0x3A, [33, 34]),
        ("src/classic/config/Fathom_08.json", 0x3B, [1, 2, 3]),
        ("src/classic/config/Centaur_08.json", 0x3B, [1, 2, 17]),
        ("src/classic/config/FireballClsc_1.json", 0x3B, [28, 29, 30]),
    ],
)
def test_switch_configs(path, address, trough):
    section = config(path)["Multiball"]
    assert section["Type"] == 2
    assert section["Address"] == address
    assert set(trough) <= set(section["Out"])


def test_switches_count_the_balls_that_are_not_home(game):
    section = game.load("src/whitestar/config/Monopoly_303.json")["Multiball"]  # trough 11-14, locks 20-22
    game.state.gdata = {"Multiball": section}
    # game over: all four balls in the trough, which is how many it learns are installed
    game.in_play["GameActive"] = False
    close(game.ram, section, [11, 12, 13, 14])
    assert "BallsInPlay" not in game.status.game_report()
    game.in_play["GameActive"] = True
    close(game.ram, section, [12, 13, 14])
    assert game.status.game_report()["BallsInPlay"] == 1
    # a ball locked is home, not in play
    close(game.ram, section, [13, 14, 20])
    assert game.status.game_report()["BallsInPlay"] == 1
    # lock released with the trough's next ball: three in play
    close(game.ram, section, [14])
    assert game.status.game_report()["BallsInPlay"] == 3


def test_opto_switches_are_home_when_open(game):
    """Dracula's castle lock optos read 0 in the OS switch state while a ball blocks them."""
    section = game.load("src/wpc/config/Dracula_L1.json")["Multiball"]
    game.state.gdata = {"Multiball": section}
    optos = section["Opto"]

    def state(closed, blocked):
        close(game.ram, section, closed)
        for n in optos:
            bit = 1 << ((n - 1) % 8)
            if n in blocked:
                game.ram[section["Address"] + (n - 1) // 8] &= ~bit
            else:
                game.ram[section["Address"] + (n - 1) // 8] |= bit

    game.in_play["GameActive"] = False
    state([25, 26, 27], [])  # game over, three balls in the trough
    game.status.game_report()
    game.in_play["GameActive"] = True
    state([26, 27], [])
    assert game.status.game_report()["BallsInPlay"] == 1
    state([27], [35])  # one locked in the castle, one in play
    assert game.status.game_report()["BallsInPlay"] == 1
    state([], [35, 36])  # castle multiball about to start: 1 in play
    assert game.status.game_report()["BallsInPlay"] == 1
    state([], [])  # castle released: three in play
    assert game.status.game_report()["BallsInPlay"] == 3


@pytest.mark.parametrize("name, locked", [("FishTales_L4", 0x59D), ("FishTales_L5", 0x5B0)])
def test_a_ball_locked_where_no_switch_sees_it_is_not_in_play(game, name, locked):
    """Fish Tales locks balls in the reel, which has no switches: the game's own count covers them."""
    section = game.load("src/wpc/config/" + name + ".json")["Multiball"]
    assert section["Locked"] == locked
    game.state.gdata = {"Multiball": section}
    game.in_play["GameActive"] = False
    close(game.ram, section, [6, 7, 8])
    game.status.game_report()
    game.in_play["GameActive"] = True
    close(game.ram, section, [7, 8])
    assert game.status.game_report()["BallsInPlay"] == 1
    # one locked and the next one served, then two locked: still one ball in play
    game.ram[locked] = 1
    close(game.ram, section, [8])
    assert game.status.game_report()["BallsInPlay"] == 1
    game.ram[locked] = 2
    close(game.ram, section, [])
    assert game.status.game_report()["BallsInPlay"] == 1
    # multiball: the game clears its count as the reel lets them go
    game.ram[locked] = 0
    assert game.status.game_report()["BallsInPlay"] == 3


def test_a_rise_in_balls_in_play_has_to_last(game):
    """A ball rolling to its lock as the next one is served is not a multiball."""
    section = game.load("src/wpc/config/FishTales_L4.json")["Multiball"]
    game.state.gdata = {"Multiball": section}
    game.events._MULTIBALL_MS = game.hold
    game.in_play["GameActive"] = False
    close(game.ram, section, [6, 7, 8])
    game.status.game_report()
    game.in_play["GameActive"] = True
    close(game.ram, section, [7, 8])
    assert game.status.game_report()["BallsInPlay"] == 1
    # the next ball is served before the game has counted the locked one
    close(game.ram, section, [8])
    assert game.status.game_report()["BallsInPlay"] == 1
    game.clock[0] += 2000
    assert game.status.game_report()["BallsInPlay"] == 1
    game.ram[section["Locked"]] = 1
    game.clock[0] += 2000
    assert game.status.game_report()["BallsInPlay"] == 1
    # a real multiball lasts, and a drained ball shows at once
    game.ram[section["Locked"]] = 0
    close(game.ram, section, [])
    assert game.status.game_report()["BallsInPlay"] == 1
    game.clock[0] += game.hold
    assert game.status.game_report()["BallsInPlay"] == 3
    close(game.ram, section, [8])
    assert game.status.game_report()["BallsInPlay"] == 2


def test_switches_learn_while_a_game_is_on(game):
    """Booted mid game: it never counts more balls than it has seen home."""
    section = game.load("src/sys11/config/Elvira_LA2.json")["Multiball"]
    game.state.gdata = {"Multiball": section}
    close(game.ram, section, [12, 13])
    assert game.status.game_report()["BallsInPlay"] == 0
    close(game.ram, section, [13])
    assert game.status.game_report()["BallsInPlay"] == 1


RAM_SIZE = {"sys11": 0x800, "whitestar": 0x2000, "data_east": 0x2000, "wpc": 0x2000}


@pytest.mark.parametrize("system", sorted(RAM_SIZE))
def test_switch_layout_holds_in_every_config(system):
    found = 0
    for path in sorted((REPO_ROOT / "src" / system / "config").glob("*.json")):
        section = json.loads(path.read_text(encoding="utf-8")).get("Multiball", {})
        if section.get("Type") == 2:
            found += 1
            out = section["Out"]
            assert out and len(set(out)) == len(out), path.name
            assert all(1 <= n <= 64 for n in out + section.get("Opto", [])), path.name
            assert not set(out) & set(section.get("Opto", [])), path.name
            assert section["Address"] + 8 <= RAM_SIZE[system], path.name
    assert found >= (4 if system == "wpc" else 10)
