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
CONFIGS = {path.stem: path.relative_to(ROOT).as_posix() for path in sorted(ROOT.glob("src/*/config/*.json")) if "Live" in json.loads(path.read_text(encoding="utf-8"))}


def shown(game, up=1):
    """What poll_fast adds for the player up"""
    game.events.read_live({"PlayerUp": up, "GameActive": True})
    return game.events.live


def load(game, name):
    game.state.gdata = {"Live": game.load(CONFIGS[name])["Live"]}
    game.events.load_live()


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
    assert shown(game, 2) == {"Raft": (3, 8), "RIVER": "R V  "}
    assert shown(game, 1) == {"Raft": (1, 8), "RIVER": "     "}
    game.ram[0xA37] = 11  # past the last raft
    assert shown(game, 1)["Raft"] == (8, 8)


@pytest.mark.parametrize("name", ["FishTales_L4", "FishTales_L5"])
def test_fish_tales_lights_the_lie_letters(game, name):
    load(game, name)
    game.ram[0x280] = 0b10100011  # L and E, and two bits that are something else
    assert shown(game)["LIE"] == "L E"


@pytest.mark.parametrize("name", CONFIGS)
def test_every_config_gives_what_the_page_can_draw(game, name):
    load(game, name)
    assert game.events._live
    random.seed(1)
    for ram in (bytes(0x2000), b"\xff" * 0x2000, random.randbytes(0x2000)):
        game.ram[:] = ram
        for up in (1, 2, 3, 4):
            for key, value in json.loads(json.dumps(shown(game, up) or {})).items():
                assert key and len(key) <= 24
                if isinstance(value, list):
                    amount, full = value
                    assert isinstance(amount, int) and full > 0
                else:
                    assert value is True or isinstance(value, (int, str))
    assert game.events._live  # nothing turned it off


@pytest.mark.parametrize("lines", [["if ram[1540] show"], ["show['A'] = ram[99999]"], ["nonsense()"]])
def test_a_bad_config_only_loses_its_own_fields(game, lines):
    game.state.gdata = {"Live": lines}
    game.events.load_live()
    assert shown(game) is None
    assert game.events._live is None


def test_a_title_without_the_section_adds_nothing(game):
    game.state.gdata = {}
    game.events.load_live()
    assert shown(game) is None


def test_the_live_page_gets_them_and_origin_does_not(game, monkeypatch):
    """Origin keeps every state that differs from the last: a running clock would fill its database."""
    sent = []
    monkeypatch.setattr(game.status, "push_game_state", lambda report: sent.append(dict(report)))
    load(game, "SafeCracker_18")
    game.ram[1540] = 158
    game.in_play.update(PlayerUp=1, Scores=[0, 0, 0, 0], BallInPlay=1)
    game.status.poll_fast()
    assert game.events.live == {"Time left": (158, 200)}
    assert sent and sent[0] == game.status.cached_report() and "Live" not in sent[0]
    game.in_play["GameActive"] = False
    game.status.poll_fast()
    assert game.events.live is None


def test_a_board_without_game_ram_still_loads_the_module(game, monkeypatch):
    """EM has no shadowRam, and its diagnostics page reads the ball search numbers from GameEvents."""
    monkeypatch.setitem(sys.modules, "Shadow_Ram_Definitions", types.SimpleNamespace())
    game.state.gdata = {}
    importlib.reload(game.events).load_live()
    assert game.events.searches is None


def test_the_old_modes_section_still_goes_out_as_it_did(game):
    """Programs outside the board read "Modes" from /api/game/status: it stays what it was."""
    config = game.load(CONFIGS["FishTales_L4"])
    assert config["Modes"]["Fish Caught"] == {"Address": "0x515", "Length": 1, "Format": "u8", "OffValue": 0}
    game.state.gdata = {"Modes": config["Modes"], "Live": config["Live"]}
    game.events.load_live()
    game.ram[0x515] = 3
    game.in_play.update(PlayerUp=1, Scores=[0, 0, 0, 0], BallInPlay=1)
    game.status.poll_fast()
    assert game.status.cached_report()["Modes"] == {"Fish Caught": 3}
    assert game.events.live["Fish caught"] == 3


def backend_routes(monkeypatch):
    """add_route and route_wrapper lifted out of backend.py, which needs a board to import"""
    import ast

    source = (ROOT / "src/common/backend.py").read_text(encoding="utf-8")
    wanted = [node for node in ast.parse(source).body if getattr(node, "name", "") in ("route_wrapper", "add_route") or "_deprecated_used" in ast.unparse(node)[:20]]
    routes, logged = {}, []
    monkeypatch.setitem(sys.modules, "phew", types.ModuleType("phew"))
    monkeypatch.setitem(sys.modules, "phew.server", types.SimpleNamespace(add_route=routes.__setitem__))
    monkeypatch.setitem(sys.modules, "logger", types.SimpleNamespace(logger_instance=types.SimpleNamespace(log=logged.append)))
    made = {"json_dumps": json.dumps, "gc_collect": lambda: None}
    exec(compile(ast.Module(wanted, []), "backend.py", "exec"), made)
    return made["add_route"], routes, logged


def test_a_deprecated_route_answers_as_before_and_says_so(monkeypatch):
    add_route, routes, logged = backend_routes(monkeypatch)
    add_route("/old", deprecated="/new")(lambda request: {"a": 1})
    add_route("/new")(lambda request: {"a": 1})
    body, status, headers = routes["/old"](None)
    assert (body, status) == routes["/new"](None)[:2] == ('{"a": 1}', 200)
    assert headers["Deprecation"] == "true" and headers["Link"] == '</new>; rel="successor-version"'
    assert "Deprecation" not in routes["/new"](None)[2]
    routes["/old"](None)
    assert logged == ["BKD: deprecated route /old used, use /new"]  # once, not on every call
