"""Ball search counting, tilt events and tilt warning control.

Runs the board's own GameEvents module under CPython with the game RAM, FRAM
record, switches and Origin messages stood in. The byte behaviour copied here
(search round steps 1, 2, 3 and returns to 0; warnings left counts down to 0
and is reloaded by the game at each ball) is what PinMAME showed for WPC.
System 11 counts plumb bob hits up to a limit adjustment instead (High Speed,
Bad Cats, Taxi and Dr Dude in PinMAME: 0, 1, 2, 3 = tilted with the limit at 3).
Whitestar and Data East count warnings and flag the tilt in another byte
(Monopoly and Godzilla in PinMAME).
"""

from __future__ import annotations

import importlib
import json
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SEARCH = 1171
_TILT = 1175


@pytest.fixture()
def board(monkeypatch, load_data_mapper):
    ram = bytearray(0x2000)
    sent = []
    extras = {"other": 1}
    game = {"ball": 0, "player": 1}
    subscribed = {}

    def module(name, **attrs):
        mod = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(mod, key, value)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    module("micropython", const=lambda value: value)
    module("Shadow_Ram_Definitions", shadowRam=ram)
    module("logger", logger_instance=types.SimpleNamespace(log=print))
    module("faults")
    shared = module("SharedState", gdata={"BallSearch": {"Type": 10, "Address": _SEARCH}, "Tilt": {"Type": 10, "Address": _TILT}})
    module("origin", send_origin_message=lambda kind, data=None: sent.append((kind, data)))
    module("SPI_DataStore", read_record=lambda name, index=0: dict(extras), write_record=lambda name, record, index=0: extras.update(record))
    module("Switches", subscribe=lambda name, callback: subscribed.update({name: callback}))
    module("phew")
    module("phew.server", schedule=lambda *args: None)
    monkeypatch.syspath_prepend(str(REPO_ROOT / "src" / "common"))
    monkeypatch.delitem(sys.modules, "GameEvents", raising=False)

    def use(hardware):
        """Run on this hardware's own DataMapper, with the ball and player up set by the test"""
        mapper = load_data_mapper(hardware)
        mapper.get_ball_in_play = lambda: game["ball"]
        mapper.get_player_up = lambda: game["player"]

    use("wpc")
    ball_search = importlib.import_module("GameEvents")
    return types.SimpleNamespace(m=ball_search, ram=ram, sent=sent, extras=extras, game=game, subscribed=subscribed, shared=shared, use=use)


def test_every_search_round_is_counted_and_sent(board):
    board.m.initialize()
    assert board.m.searches == 0
    for search_round in (0, 1, 1, 2, 3, 0, 0, 1):
        board.ram[_SEARCH] = search_round
        board.m.poll()
    assert board.m.searches == 4
    assert [data for kind, data in board.sent if kind == "ball_search"] == [
        {"round": 1, "count": 1},
        {"round": 2, "count": 2},
        {"round": 3, "count": 3},
        {"round": 1, "count": 4},
    ]


def play_game(board, searches):
    board.game["ball"] = 1
    board.m.poll()
    for _ in range(searches):
        board.ram[_SEARCH] = 1
        board.m.poll()
        board.ram[_SEARCH] = 0
        board.m.poll()
    board.game["ball"] = 0
    board.m.poll()


def test_searches_per_game_is_a_plain_average_for_the_first_games(board):
    board.m.initialize()
    for searches in (2, 0, 1, 1):
        play_game(board, searches)
    assert (board.m.games, board.m.average) == (4, 256)  # 4 searches in 4 games, in 256ths
    assert board.extras["other"] == (0xB6 << 24) | (4 << 16) | 256


def test_after_a_hundred_games_each_new_game_moves_the_average_a_little(board):
    board.extras["other"] = (0xB6 << 24) | (100 << 16) | 256  # one search a game so far
    board.m.initialize()
    play_game(board, 3)
    assert board.m.games == 100
    assert board.m.average == (256 * 100 + 3 * 256) // 101
    for _ in range(600):
        play_game(board, 0)
    assert board.m.average == 0  # and it fades all the way out


def test_only_the_average_is_kept_across_a_restart(board):
    board.m.initialize()
    play_game(board, 2)
    board.m.set_tilt_warnings(5, True)
    writes = board.extras["other"]
    board.ram[_SEARCH] = 1
    board.m.poll()  # a search outside a game changes nothing that is stored
    assert board.extras["other"] == writes

    board.m.searches = board.m.tilt_warnings = None
    board.m.average = board.m.games = 0
    board.m.initialize()
    assert (board.m.searches, board.m.games, board.m.average, board.m.tilt_warnings) == (0, 1, 512, 0)


def test_a_board_that_never_saved_starts_at_zero(board):
    board.extras["other"] = 1
    board.m.initialize()
    assert (board.m.searches, board.m.games, board.m.average, board.m.tilt_warnings) == (0, 0, 0, 0)


def test_title_without_the_sections_reports_not_available(board):
    board.shared.gdata = {"BallSearch": {"Type": 0}, "Tilt": {"Type": 0}}
    board.m.initialize()
    assert (board.m.searches, board.m.tilt_warnings) == (None, None)
    assert board.subscribed == {}


def test_warnings_tilt_and_slam_go_to_origin(board):
    board.m.initialize()
    board.game["ball"] = 2
    for left in (3, 3, 2, 1, 0, 0):
        board.ram[_TILT] = left
        board.m.poll()
    board.subscribed["Slam Tilt"](20)
    assert board.sent == [
        ("tilt_warning", {"left": 2, "ball": 2, "player": 1}),
        ("tilt_warning", {"left": 1, "ball": 2, "player": 1}),
        ("tilt", {"left": 0, "ball": 2, "player": 1}),
        ("slam_tilt", {"ball": 2, "player": 1}),
    ]


def test_the_games_reload_at_a_new_ball_is_not_a_warning(board):
    board.m.initialize()
    board.game["ball"] = 1
    for left in (3, 2, 1):
        board.ram[_TILT] = left
        board.m.poll()
    board.sent.clear()
    board.game["ball"] = 2
    board.ram[_TILT] = 3
    board.m.poll()
    board.game["ball"] = 0
    board.m.poll()
    assert board.sent == []


def test_every_ball_setting_is_applied_to_each_ball_and_after_an_extra_ball(board):
    board.m.initialize()
    board.m.set_tilt_warnings(1, True)
    board.game["ball"] = 1
    board.ram[_TILT] = 3
    board.m.poll()
    assert board.ram[_TILT] == 1

    board.ram[_TILT] = 0  # sudden death: the first hit tilts
    board.m.poll()
    assert board.sent == [("tilt", {"left": 0, "ball": 1, "player": 1})]

    board.ram[_TILT] = 3  # same ball number again (extra ball): the game loads its own count
    board.m.poll()
    assert board.ram[_TILT] == 1

    board.game["player"] = 2
    board.ram[_TILT] = 3
    board.m.poll()
    assert board.ram[_TILT] == 1

    board.m.set_tilt_warnings(0, True)  # back to the game's setting
    board.game["ball"] = 2
    board.ram[_TILT] = 3
    board.m.poll()
    assert board.ram[_TILT] == 3


def test_one_time_leniency_only_touches_the_ball_in_play(board):
    board.m.initialize()
    board.m.set_tilt_warnings(9, False)  # no game running: nothing to write
    assert board.ram[_TILT] == 0

    board.game["ball"] = 1
    board.ram[_TILT] = 1
    board.m.poll()
    board.m.set_tilt_warnings(9, False)
    assert board.ram[_TILT] == 9
    board.m.poll()
    board.ram[_TILT] = 8
    board.m.poll()
    assert board.sent == [("tilt_warning", {"left": 8, "ball": 1, "player": 1})]

    board.game["ball"] = 2
    board.ram[_TILT] = 3
    board.m.poll()
    assert board.ram[_TILT] == 3
    assert board.m.tilt_warnings == 0


def test_hits_left_are_kept_for_the_live_game_status(board):
    board.m.initialize()
    assert board.m.tilt_left is None  # nothing read yet
    board.game["ball"] = 1
    for left, expected in ((3, 3), (2, 2), (0, 0)):
        board.ram[_TILT] = left
        board.m.poll()
        assert board.m.tilt_left == expected


_HITS = 0xB3
_LIMIT = 0x789


@pytest.fixture()
def sys11(board):
    board.use("sys11")
    board.shared.gdata = {"Tilt": {"Type": 1, "Address": _HITS, "LimitAdr": _LIMIT}}
    board.ram[_LIMIT] = 3
    board.m.initialize()
    return board


def test_system11_hits_count_up_to_the_limit(sys11):
    assert (sys11.m.searches, sys11.m.tilt_warnings) == (None, 0)
    sys11.game["ball"] = 1
    for hits in (0, 1, 2, 3, 3):
        sys11.ram[_HITS] = hits
        sys11.m.poll()
    sys11.subscribed[6](6)
    assert sys11.sent == [
        ("tilt_warning", {"left": 2, "ball": 1, "player": 1}),
        ("tilt_warning", {"left": 1, "ball": 1, "player": 1}),
        ("tilt", {"left": 0, "ball": 1, "player": 1}),
        ("slam_tilt", {"ball": 1, "player": 1}),
    ]


def test_system11_sudden_death_and_back(sys11):
    sys11.m.set_tilt_warnings(1, True)
    sys11.game["ball"] = 1
    sys11.m.poll()
    assert sys11.ram[_HITS] == 2  # one hit from the limit
    sys11.ram[_HITS] = 3
    sys11.m.poll()
    assert sys11.sent == [("tilt", {"left": 0, "ball": 1, "player": 1})]

    sys11.game["ball"] = 2
    sys11.ram[_HITS] = 0  # the game clears its count for the new ball
    sys11.m.poll()
    assert sys11.ram[_HITS] == 2


def test_system11_leniency_beyond_the_games_limit(sys11):
    sys11.m.set_tilt_warnings(5, True)
    sys11.game["ball"] = 1
    sys11.m.poll()
    assert sys11.ram[_HITS] == 0
    left = []
    for _ in range(5):
        sys11.ram[_HITS] += 1  # a hit
        sys11.m.poll()
        left.append(sys11.sent[-1])
        sys11.m.poll()  # nothing new between hits
    assert [data["left"] for kind, data in left] == [4, 3, 2, 1, 0]
    assert [kind for kind, data in left] == ["tilt_warning"] * 4 + ["tilt"]
    assert sys11.ram[_HITS] == 3
    assert sys11.ram[_LIMIT] == 3  # the adjustment is never written


def test_system11_banked_warnings_do_not_carry_to_the_next_ball(sys11):
    sys11.game["ball"] = 1
    sys11.m.poll()
    sys11.m.set_tilt_warnings(6, False)
    sys11.game["ball"] = 2
    sys11.ram[_HITS] = 0
    sys11.m.poll()
    sys11.ram[_HITS] = 1
    sys11.m.poll()
    assert sys11.sent == [("tilt_warning", {"left": 2, "ball": 2, "player": 1})]
    assert sys11.ram[_HITS] == 1


_WARNED = 0x1D8
_WS_LIMIT = 0x1E11
_FLAGS = 0x1C0


@pytest.fixture()
def whitestar(board):
    # Monopoly in PinMAME: one warning, the next hit sets bit 1 of the flag byte
    board.use("whitestar")
    board.shared.gdata = {"Tilt": {"Type": 20, "Address": _WARNED, "LimitAdr": _WS_LIMIT, "FlagAdr": _FLAGS}}
    board.ram[_WS_LIMIT] = 1
    board.ram[_FLAGS] = 1
    board.m.initialize()
    return board


def test_whitestar_warning_then_tilt_from_the_flag(whitestar):
    assert (whitestar.m.searches, whitestar.m.tilt_warnings) == (None, 0)
    whitestar.game["ball"] = 1
    whitestar.m.poll()
    whitestar.ram[_WARNED] = 1
    whitestar.m.poll()
    whitestar.ram[_FLAGS] = 3  # tilted, the count stays where it was
    whitestar.m.poll()
    whitestar.m.poll()
    whitestar.game["ball"] = 2
    whitestar.ram[_WARNED] = 0
    whitestar.ram[_FLAGS] = 1
    whitestar.m.poll()
    assert whitestar.sent == [
        ("tilt_warning", {"left": 1, "ball": 1, "player": 1}),
        ("tilt", {"left": 0, "ball": 1, "player": 1}),
    ]


def test_whitestar_sudden_death_and_leniency(whitestar):
    whitestar.m.set_tilt_warnings(1, True)
    whitestar.game["ball"] = 1
    whitestar.m.poll()
    assert whitestar.ram[_WARNED] == 1  # already at the limit: the next hit tilts
    whitestar.ram[_FLAGS] = 3
    whitestar.m.poll()
    assert whitestar.sent == [("tilt", {"left": 0, "ball": 1, "player": 1})]

    del whitestar.sent[:]
    whitestar.m.set_tilt_warnings(4, True)
    whitestar.game["ball"] = 2
    whitestar.ram[_WARNED] = 0
    whitestar.ram[_FLAGS] = 1
    whitestar.m.poll()
    for _ in range(3):
        assert whitestar.ram[_WARNED] == 0  # the hit is handed back while warnings are owed
        whitestar.ram[_WARNED] = 1
        whitestar.m.poll()
        whitestar.m.poll()
    assert whitestar.ram[_WARNED] == 1
    whitestar.ram[_FLAGS] = 3
    whitestar.m.poll()
    assert [(kind, data["left"]) for kind, data in whitestar.sent] == [("tilt_warning", 3), ("tilt_warning", 2), ("tilt_warning", 1), ("tilt", 0)]
    assert whitestar.ram[_WS_LIMIT] == 1  # the adjustment is never written


def test_whitestar_search_rounds_start_again_from_two(whitestar):
    whitestar.shared.gdata["BallSearch"] = {"Type": 20, "Address": _SEARCH}
    whitestar.m.initialize()
    for search_round in (0, 1, 2, 3, 4, 4, 2, 3, 0, 0, 1):
        whitestar.ram[_SEARCH] = search_round
        whitestar.m.poll()
    assert whitestar.m.searches == 7
    assert [data["round"] for kind, data in whitestar.sent] == [1, 2, 3, 4, 2, 3, 1]


def test_early_data_east_counts_one_past_the_limit(board):
    # Time Machine in PinMAME: limit 1, a warning, then the count goes to 2 and the flag to 3
    board.use("data_east")
    board.shared.gdata = {"Tilt": {"Type": 20, "Address": 0x67D, "LimitAdr": 0x1F95, "FlagAdr": 0x660}}
    board.ram[0x1F95] = 1
    board.m.initialize()
    board.game["ball"] = 1
    board.m.poll()
    board.ram[0x67D], board.ram[0x660] = 1, 1
    board.m.poll()
    board.ram[0x67D], board.ram[0x660] = 2, 3
    board.m.poll()
    assert [(kind, data["left"]) for kind, data in board.sent] == [("tilt_warning", 1), ("tilt", 0)]


def test_a_title_with_only_the_tilted_flag_reports_tilts(board):
    board.use("data_east")
    board.shared.gdata = {"Tilt": {"Type": 21, "FlagAdr": 0xB8}}
    board.m.initialize()
    assert board.m.tilt_warnings is None  # nothing to set
    board.game["ball"] = 2
    board.ram[0xB8] = 1
    board.m.poll()
    board.ram[0xB8] = 3
    board.m.poll()
    board.m.poll()
    board.game["ball"] = 3
    board.ram[0xB8] = 0x21
    board.m.poll()
    assert board.sent == [("tilt", {"left": 0, "ball": 2, "player": 1})]


def test_a_classic_reports_the_tilt_lamp_lighting(board):
    """Bally and Stern MPU-100: no warnings, the TILT lamp (0 = lit) at 0x20C bit 7."""
    board.use("classic")
    board.shared.gdata = {"Tilt": {"Type": 30, "Address": 0x20C, "Mask": 0x80}}
    board.m.initialize()
    assert board.m.tilt_warnings is None  # nothing to set
    assert board.subscribed == {}  # no switch names on classics
    board.game["ball"] = 1
    board.ram[0x20C] = 0xAF  # lamp out, Game Over lamp (bit 6) out
    board.m.poll()
    assert board.m.tilt_left == 1
    board.ram[0x20C] = 0x0F  # TILT lit
    board.m.poll()
    board.m.poll()
    assert board.m.tilt_left == 0
    board.game["ball"] = 2  # next ball, lamp out again
    board.ram[0x20C] = 0xAF
    board.m.poll()
    assert board.m.tilt_left == 1
    assert board.sent == [("tilt", {"left": 0, "ball": 1, "player": 1})]


def test_every_classic_tilt_is_the_tilt_lamp():
    seen = 0
    for path in sorted((REPO_ROOT / "src/classic/config").glob("*.json")):
        tilt = json.loads(path.read_text()).get("Tilt")
        if tilt:
            seen += 1
            assert tilt == {"Type": 30, "Address": 0x20C, "Mask": 0x80}, path.name
    assert seen > 50


def test_whitestar_and_data_east_configs_have_all_three_addresses():
    seen = 0
    for system in ("whitestar", "data_east"):
        for path in sorted((REPO_ROOT / "src" / system / "config").glob("*.json")):
            tilt = json.loads(path.read_text()).get("Tilt")
            if tilt and tilt["Type"] == 21:
                assert set(tilt) == {"Type", "FlagAdr"} and tilt["FlagAdr"] < 0x100, path.name
            elif tilt and tilt["Address"] == 0x67D:
                assert (tilt["LimitAdr"], tilt["FlagAdr"]) in {(0x795, 0x660), (0x1F95, 0x660)}, path.name
            elif tilt:
                seen += 1
                assert tilt["Type"] == 20 and tilt["FlagAdr"] < tilt["Address"] < 0x400, path.name
                assert 0x1E0C <= tilt["LimitAdr"] <= 0x1E16, path.name
                search = json.loads(path.read_text())["BallSearch"]
                assert search["Type"] == 0 or (search["Type"] == 20 and tilt["Address"] < search["Address"] < 0x400), path.name
    assert seen == 42


def test_a_link_config_lays_its_own_sections_over_its_target(monkeypatch, tmp_path):
    lines = [
        'Base_1{"GameInfo": {"GameName": "Game"}, "BallInPlay": {"Type": 1, "Address": 5}, "Tilt": {"Type": 10, "Address": 100}}',
        'Link_2{"GameInfo": {"GameName": "Game", "LinkTo": "Base_1"}, "Tilt": {"Type": 10, "Address": 104}}',
        'Plain_3{"GameInfo": {"GameName": "Other Name", "LinkTo": "Base_1"}}',
    ]
    for name in ("logger", "SPI_DataStore", "SharedState", "faults", "deflate"):
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(logger_instance=types.SimpleNamespace(log=lambda line: None)))
    monkeypatch.syspath_prepend(str(REPO_ROOT / "src" / "common"))
    monkeypatch.delitem(sys.modules, "GameDefsLoad", raising=False)
    loader = importlib.import_module("GameDefsLoad")
    monkeypatch.setattr(loader, "iter_config_lines", lambda: iter(lines))

    assert loader.find_config_in_file("Link_2") == {"GameInfo": {"GameName": "Game"}, "BallInPlay": {"Type": 1, "Address": 5}, "Tilt": {"Type": 10, "Address": 104}}
    assert loader.find_config_in_file("Plain_3")["GameInfo"] == {"GameName": "Other Name"}
    assert loader.find_config_in_file("Plain_3")["Tilt"] == {"Type": 10, "Address": 100}
    assert loader.find_config_in_file("Base_1")["Tilt"] == {"Type": 10, "Address": 100}


def test_system11_search_is_the_signature_showing_up_anywhere_in_ram(board):
    signature = [0xDC, 0x8B, 0xA0, 0x6C]
    board.use("sys11")
    board.shared.gdata = {"BallSearch": {"Type": 1, "Signature": signature}}
    board.m.initialize()
    board.ram[0x3D0:0x3D3] = bytes(signature[:3])  # part of it is not a search
    for address in (0, 0x3D0, 0x3D0, 0, 0x514, 0):  # the thread block moves between searches
        if address:
            board.ram[address : address + 4] = bytes(signature)
        board.m.poll()
        board.ram[address : address + 4] = bytes(4)
    assert board.m.searches == 2
    assert board.sent == [("ball_search", {"round": 1, "count": 1}), ("ball_search", {"round": 1, "count": 2})]


def test_system11_countdown_search_fires_when_the_marker_leaves_after_one(board):
    marker = [0x56, 0x56, 0x60, 0x84]
    board.use("sys11")
    board.shared.gdata = {"BallSearch": {"Type": 2, "Signature": marker}}
    board.m.initialize()
    # None = marker not in RAM. A switch hit sends the count back to 15, a drain removes the marker early.
    for count in (None, 15, 14, 2, 1, 1, None, None, 10, 2, 1, 15, 14, None, 15, 1, None):
        board.ram[0x410:0x415] = bytes(marker + [count]) if count else bytes(5)
        board.m.poll()
    assert board.m.searches == 2


def test_system11_search_signatures_are_long_enough_to_be_unique():
    seen = 0
    for path in sorted((REPO_ROOT / "src" / "sys11" / "config").glob("*.json")):
        search = json.loads(path.read_text()).get("BallSearch")
        if search and search["Type"]:
            seen += 1
            assert search["Type"] in (1, 2) and set(search) == {"Type", "Signature"}, path.name
            assert 4 <= len(search["Signature"]) <= 6 and len(set(search["Signature"])) >= 3, path.name
            assert all(0 <= value <= 255 for value in search["Signature"]), path.name
    assert seen == 9


def test_every_address_is_inside_the_ram_vector_shadows():
    # System 11 and 9 boards shadow 2K of game RAM, the others 8K
    for system, size in (("sys11", 0x800), ("wpc", 0x2000), ("data_east", 0x2000), ("whitestar", 0x2000)):
        for path in sorted((REPO_ROOT / "src" / system / "config").glob("*.json")):
            config = json.loads(path.read_text())
            for section in ("BallSearch", "Tilt"):
                for key, value in config.get(section, {}).items():
                    if key.endswith(("Address", "Adr")):
                        assert 0 < value < size, (path.name, section, key)


def test_system11_configs_point_at_the_tilt_bytes_the_roms_use():
    seen = 0
    for path in sorted((REPO_ROOT / "src" / "sys11" / "config").glob("*.json")):
        tilt = json.loads(path.read_text()).get("Tilt")
        if tilt and tilt["Type"] == 1:
            seen += 1
            assert (tilt["Address"], tilt["LimitAdr"]) in {(173, 1929), (175, 1929), (176, 1929), (179, 1929), (185, 1929), (212, 1933)}, path.name
    assert seen >= 35


def test_every_wpc_config_with_addresses_has_both_and_in_low_ram():
    seen = 0
    for path in sorted((REPO_ROOT / "src" / "wpc" / "config").glob("*.json")):
        config = json.loads(path.read_text())
        search, tilt = config.get("BallSearch"), config.get("Tilt")
        assert (search is None) == (tilt is None), path.name
        if search and search["Type"] == 10:
            seen += 1
            assert tilt["Type"] == 10 and 2 <= tilt["Address"] - search["Address"] <= 4, path.name
            assert 0x400 < search["Address"] < 0x600, path.name
    assert seen >= 55
