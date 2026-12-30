"""Setting a special format: when it takes over, and what it leaves behind."""

import importlib
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def board(monkeypatch):
    playing = [False]
    subscribed = []
    state = types.SimpleNamespace(gdata={}, active_format={}, gameCounter=0)
    stubs = {
        "SharedState": state,
        "DataMapper": types.SimpleNamespace(get_game_active=lambda: playing[0], get_players_in_game=lambda: 1),
        "SPI_DataStore": types.SimpleNamespace(read_record=lambda name, index=0: {"enter_initials_on_game": False}),
        "Switches": types.SimpleNamespace(
            subscribe=lambda name, callback: subscribed.append(name) or True,
            unsubscribe=lambda name, callback: subscribed.remove(name),
        ),
        "logger": types.SimpleNamespace(logger_instance=types.SimpleNamespace(log=print)),
        "phew": types.ModuleType("phew"),
        "phew.server": types.SimpleNamespace(schedule=lambda *args: None),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(ROOT / "src" / "common"))
    monkeypatch.delitem(sys.modules, "Formats", raising=False)
    formats = importlib.import_module("Formats")
    state.gdata = json.loads((ROOT / "src/wpc/config/FishTales_L5.json").read_text(encoding="utf-8"))
    formats.initialize()
    yield types.SimpleNamespace(formats=formats, state=state, playing=playing, subscribed=subscribed)
    sys.modules.pop("Formats", None)


def test_a_format_waits_for_the_game_to_end(board):
    board.playing[0] = True
    assert board.formats.set_active_format(1)
    board.formats.formats_run()
    assert board.state.active_format["Name"] == "Standard"
    board.playing[0] = False
    board.formats.formats_run()
    assert board.state.active_format["Name"] == "Limbo"


def test_new_options_for_the_format_in_use_are_taken(board):
    for percent in (5, 12):
        board.formats.set_active_format(5, {"ScoreDecay": {"Value": percent}})
        board.formats.formats_run()
        assert board.state.active_format["Options"]["ScoreDecay"]["Value"] == percent


def test_golf_lets_go_of_its_old_target(board):
    def play(target):
        board.formats.set_active_format(3, {"Target": {"Value": target}})
        board.formats.formats_run()
        board.playing[0] = True
        board.formats.formats_run()

    play("Spinner")
    assert board.subscribed == ["Spinner"]
    # the game ends, and another target is picked for the next one
    board.formats.game_state = 0
    board.playing[0] = False
    play("Captive Ball")
    assert board.subscribed == ["Captive Ball"]
    board.formats.game_state = 0
    board.playing[0] = False
    board.formats.set_active_format(0)
    board.formats.formats_run()
    assert board.subscribed == []
