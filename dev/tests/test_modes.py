"""What only one title shows on the live page: the few lines of Python in its config."""

from __future__ import annotations

import importlib
import json
import random
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = {path.stem: path.relative_to(ROOT).as_posix() for path in sorted(ROOT.glob("src/*/config/*.json")) if "Modes" in json.loads(path.read_text(encoding="utf-8"))}


def shown(game, up=1):
    """What poll_fast adds for the player up"""
    data = {"PlayerUp": up}
    game.events.add_modes(data)
    return data.get("Modes")


def load(game, name):
    game.state.gdata = {"Modes": game.load(CONFIGS[name])["Modes"]}
    game.events.load_modes()


def test_safe_cracker_shows_the_clock_then_sudden_death(game):
    load(game, "SafeCracker_18")
    assert shown(game) is None  # a game that just started: the clock is not set yet
    game.ram[1540] = 158
    assert shown(game) == {"Time left": (158, 200)}
    game.ram[1540] = 0
    game.ram[5792 + 6 + 3] = 0x10
    assert shown(game, 2) == {"Sudden death": True}
    assert shown(game, 1) is None


@pytest.mark.parametrize(
    "name, key, first, stride",
    [
        ("TwilightZone_92", "Door panels", 0x71A, 63),
        ("TwilightZn_94H", "Door panels", 0x74F, 63),
        ("WCSoccer_LX2", "Goals", 0x7C9, 72),
        ("AttackMars_113b", "Martians destroyed", 0x895, 80),
        ("AttackMars_113b", "Saucers destroyed", 0x888, 80),
        ("AttackMars_11", "Martians destroyed", 0x88F, 79),
        ("AttackMars_10", "Martians destroyed", 0x874, 78),
        ("NoGoodGofer_13", "Hole", 0x924, 122),
        ("Medieval_109", "Castles destroyed", 0x961, 104),
        ("Medeival_L4", "Castles destroyed", 0x958, 104),
        ("AddamsFam_L2", "Mansion rooms", 0x758, 61),
        ("AddamsFam_H4", "Mansion rooms", 0x78A, 61),
        ("AddamsFam_L5", "Mansion rooms", 0x783, 61),
    ],
)
def test_a_players_own_count_follows_the_player_up(game, name, key, first, stride):
    load(game, name)
    for player in range(4):
        game.ram[first + stride * player] = player + 3
    for player in range(4):
        value = shown(game, player + 1)[key]
        assert (value[0] if isinstance(value, tuple) else value) == player + 3


def test_addams_family_shows_the_seance_clock_only_during_the_seance(game):
    load(game, "AddamsFam_L2")
    for stage, seconds, clock in ((1, 20, (20, 20)), (3, 3, (3, 20)), (1, 0, None), (4, 14, None), (0, 0, None)):
        game.ram[1719], game.ram[1720] = stage, seconds
        assert shown(game).get("Seance") == clock


@pytest.mark.parametrize("name, fish, monster", [("FishTales_L4", 0x515, 0x351), ("FishTales_L5", 0x528, 0x354)])
def test_fish_tales_shows_the_monster_fish_score_only_while_it_counts_down(game, name, fish, monster):
    load(game, name)
    game.ram[fish] = 2
    # the bytes hold other things between modes, and stay at the 5 million floor after it
    for value, score in ((b"\x02\x00", 20000000), (b"\x01\x68", 16800000), (b"\x00\x50", None), (b"\x00\x10", None), (b"\x36\x20", None)):
        game.ram[monster : monster + 2] = value
        assert shown(game).get("Monster Fish") == score
        assert shown(game)["Fish caught"] == 2


def test_white_water_shows_the_raft_and_the_river_letters_of_the_player_up(game):
    load(game, "WhiteWater_L5")
    game.ram[0xA37 + 62], game.ram[0xA2B + 62] = 2, 0b0101
    assert shown(game, 2) == {"Raft": (3, 8), "River": ("RIVER", 0b0101)}
    assert shown(game, 1) == {"Raft": (1, 8), "River": ("RIVER", 0)}
    game.ram[0xA37] = 11  # past the last raft
    assert shown(game, 1)["Raft"] == (8, 8)


@pytest.mark.parametrize("name", ["FishTales_L4", "FishTales_L5"])
def test_fish_tales_lights_the_lie_letters(game, name):
    load(game, name)
    game.ram[0x280] = 0b10100011  # L and E, and two bits that are something else
    assert shown(game)["Next bonus X"] == ("LIE", 0b101)


@pytest.mark.parametrize("name", CONFIGS)
def test_every_config_gives_what_the_page_can_draw(game, name):
    load(game, name)
    assert game.events._modes
    random.seed(1)
    for ram in (bytes(0x2000), b"\xff" * 0x2000, random.randbytes(0x2000)):
        game.ram[:] = ram
        for up in (1, 2, 3, 4):
            for key, value in json.loads(json.dumps(shown(game, up) or {})).items():
                assert key and len(key) <= 24
                if isinstance(value, list):
                    amount, full = value
                    if isinstance(amount, str):  # letters, and which are lit
                        assert amount and isinstance(full, int) and full >= 0
                    else:
                        assert isinstance(amount, int) and full > 0
                else:
                    assert value is True or isinstance(value, (int, str))
    assert game.events._modes  # nothing turned it off


@pytest.mark.parametrize("lines", [["if ram[1540] show"], ["show['A'] = ram[99999]"], ["nonsense()"]])
def test_a_bad_config_only_loses_its_own_fields(game, lines):
    game.state.gdata = {"Modes": lines}
    game.events.load_modes()
    assert shown(game) is None
    assert game.events._modes is None


def test_a_title_without_the_section_adds_nothing(game):
    game.state.gdata = {}
    game.events.load_modes()
    assert shown(game) is None


def test_the_live_page_gets_them_and_origin_does_not(game, monkeypatch):
    """Origin keeps every state that differs from the last: a running clock would fill its database."""
    sent = []
    monkeypatch.setattr(game.status, "push_game_state", lambda report: sent.append(dict(report)))
    load(game, "SafeCracker_18")
    game.ram[1540] = 158
    game.in_play.update(PlayerUp=1, Scores=[0, 0, 0, 0], BallInPlay=1)
    game.status.poll_fast()
    assert game.status.cached_report()["Modes"] == {"Time left": (158, 200)}
    assert sent and "Modes" not in sent[0]
    game.in_play["GameActive"] = False
    game.status.poll_fast()
    assert "Modes" not in game.status.cached_report()


def test_a_board_without_game_ram_still_loads_the_module(game, monkeypatch):
    """EM has no shadowRam, and its diagnostics page reads the ball search numbers from GameEvents."""
    monkeypatch.setitem(sys.modules, "Shadow_Ram_Definitions", types.SimpleNamespace())
    game.state.gdata = {}
    importlib.reload(game.events).load_modes()
    assert game.events.searches is None
