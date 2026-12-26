"""Shared pytest setup for dev/tests.

Every test here runs on every PR by default. A test that only matters when
certain files change can narrow itself with

    @pytest.mark.only_when_changed("src/**", "dev/hil/*.py")

In CI (VECTOR_TESTS_BASE_REF set by unit-tests.yml) it is skipped when the PR
changes nothing matching those globs. Locally, with no base ref, it always runs.
"""

from __future__ import annotations

import fnmatch
import os
import subprocess
from functools import lru_cache

import pytest

BASE_REF_ENV = "VECTOR_TESTS_BASE_REF"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "only_when_changed(*globs): skip in CI when the PR changes no file matching the globs",
    )


@lru_cache(maxsize=1)
def _changed_files() -> tuple[str, ...] | None:
    base = os.environ.get(BASE_REF_ENV)
    if not base:
        return None
    out = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return tuple(line for line in out.splitlines() if line)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    changed = _changed_files()
    if changed is None:
        return
    for item in items:
        marker = item.get_closest_marker("only_when_changed")
        if marker is None:
            continue
        globs = marker.args
        if not any(fnmatch.fnmatch(path, glob) for path in changed for glob in globs):
            item.add_marker(pytest.mark.skip(reason=f"PR changes nothing matching {', '.join(globs)}"))


@pytest.fixture()
def load_data_mapper(monkeypatch):
    """load_data_mapper("wpc") makes src/wpc/DataMapper.py the board's DataMapper (its imports must already be stood in)."""
    import importlib.util
    import sys
    from pathlib import Path

    def load(hardware):
        path = Path(__file__).resolve().parents[2] / "src" / hardware / "DataMapper.py"
        spec = importlib.util.spec_from_file_location("DataMapper", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        monkeypatch.setitem(sys.modules, "DataMapper", module)
        for name in ("GameEvents", "GameStatus"):
            if name in sys.modules:
                sys.modules[name].DataMapper = module
        return module

    return load


@pytest.fixture()
def game(monkeypatch, load_data_mapper):
    """The board's GameStatus and GameEvents under CPython, on a real DataMapper.

    game.load("src/classic/config/Supersonic_10.json") returns that config and switches to that
    hardware's DataMapper; a test then puts the sections it wants in game.state.gdata. In play
    data comes from game.in_play, everything else from game.ram.
    """
    import importlib
    import json
    import sys
    import types
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    ram = bytearray(0x2000)
    state = types.SimpleNamespace(game_status={}, gdata={}, gameCounter=0, active_format={})
    in_play = {"GameActive": True}
    stubs = {
        "SharedState": state,
        "logger": types.SimpleNamespace(logger_instance=types.SimpleNamespace(log=print)),
        "faults": types.SimpleNamespace(),
        "origin": types.SimpleNamespace(push_game_state=lambda report: None, send_origin_message=lambda kind, data=None: None),
        "micropython": types.SimpleNamespace(const=lambda value: value),
        "SPI_DataStore": types.SimpleNamespace(read_record=lambda name, index=0: {"other": 0}, write_record=lambda name, record, index=0: None),
        "Shadow_Ram_Definitions": types.SimpleNamespace(shadowRam=ram),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(root / "src" / "common"))
    for name in ("GameEvents", "GameStatus"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    def use(hardware):
        mapper = load_data_mapper(hardware)
        mapper.get_in_play_data = lambda: dict(in_play)
        mapper.get_modes = lambda: {}

    def load(path):
        use(Path(path).parts[1])
        return json.loads((root / path).read_text(encoding="utf-8"))

    # CPython's time has no ticks: game.clock[0] is the time in ms
    import time

    clock = [0]
    monkeypatch.setattr(time, "ticks_ms", lambda: clock[0], raising=False)
    monkeypatch.setattr(time, "ticks_diff", lambda now, then: now - then, raising=False)

    use("wpc")
    status = importlib.import_module("GameStatus")
    events = importlib.import_module("GameEvents")
    # a rise in the balls in play counts at once, unless a test turns the hold back on
    hold = events._MULTIBALL_MS
    events._MULTIBALL_MS = 0
    return types.SimpleNamespace(status=status, events=events, ram=ram, in_play=in_play, state=state, use=use, load=load, clock=clock, hold=hold)
