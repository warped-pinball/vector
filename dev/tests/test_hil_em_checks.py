"""The EM board's own checks, against a stand-in board."""

import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "dev" / "hil"))
sys.modules.setdefault("serial", types.ModuleType("serial"))

import bench  # noqa: E402
import em_checks  # noqa: E402

GOOD_GAME = """SCORE: noise from the app
EM channels True
EM lamp_on 0
EM lamp_off 1
EM active True
EM scores [444440, 444440, 0, 0]
EM over False
EM leaders [444440, 0, 0, 0]
"""


def fake_repl(monkeypatch, output):
    class Repl:
        def __init__(self, _connection):
            pass

        def enter(self):
            return self

        def exec(self, code, timeout=None):
            return "2\n" if "gdata" in code and "blankStruct" not in code else output

    monkeypatch.setattr(em_checks, "Repl", Repl)


def test_a_game_that_scores_and_reaches_the_leaderboard_passes(monkeypatch):
    fake_repl(monkeypatch, GOOD_GAME)
    em_checks.play_game(object())


@pytest.mark.parametrize(
    "good, bad", [("channels True", "channels False"), ("lamp_off 1", "lamp_off 0"), ("[444440, 444440, 0, 0]", "[444440, 0, 0, 0]"), ("EM over False\n", ""), ("leaders [444440", "leaders [0")]
)
def test_a_game_that_goes_wrong_anywhere_fails(monkeypatch, good, bad):
    fake_repl(monkeypatch, GOOD_GAME.replace(good, bad))
    with pytest.raises(bench.CheckFailure):
        em_checks.play_game(object())


def calibration_client(low, high):
    body = {"status": "ok", "sensitivity": -10, "low": low, "high": high}
    return types.SimpleNamespace(send_and_receive=lambda **_kwargs: {"status": 200, "body": body})


def test_a_calibration_that_missed_a_threshold_fails():
    em_checks.check_calibration(calibration_client(29980, 34020))
    # One sweep found nothing, so the midpoint is half of the other's.
    with pytest.raises(bench.CheckFailure):
        em_checks.check_calibration(calibration_client(14000, 18000))
